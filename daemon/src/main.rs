//! `uno-daemon`: read the capture board's event records and publish each one on its own unomsg
//! topic.
//!
//! ```text
//! uno-daemon [--device PATH] [--fsync-ns N] [--status-hz N] [--list-topics] [--once]
//! ```
//!
//! The device is `/dev/uno_capture0` unless `--device` says otherwise. `--fsync-ns` programmes the
//! camera frame-sync period at start-up (0 leaves it off); `--status-hz` sets how often the
//! board's status is published to `uno.status` (0 turns it off). `--once` reads one buffer and
//! exits, for tests. `--list-topics` prints the topic table and exits.

use std::collections::HashMap;
use std::fs::File;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use uno_daemon::decode::{split_records, RECORD_BYTES};
use uno_daemon::topics::{payload, topic_for, Topic, RING_BYTES, TOPICS};
use unomsg::ShmPublisher;

const DEFAULT_DEVICE: &str = "/dev/uno_capture0";
/// One read takes at most this many records (80 bytes each, the driver hands out 64).
const BURST: usize = 64;
/// How often the main thread looks at the stop flag.
const TICK: Duration = Duration::from_millis(100);

struct Args {
    device: PathBuf,
    fsync_ns: u32,
    status_hz: u32,
    us_period_ns: u32,
    us_mask: u32,
    can_bit_hz: u32,
    imu_poll_ns: u32,
    once: bool,
    list: bool,
}

impl Args {
    fn parse(argv: impl Iterator<Item = String>) -> Result<Self, String> {
        let mut a = Args {
            device: PathBuf::from(DEFAULT_DEVICE),
            fsync_ns: 0,
            status_hz: 1,
            us_period_ns: 0,
            us_mask: 0xfff,
            can_bit_hz: 0,
            imu_poll_ns: 0,
            once: false,
            list: false,
        };
        fn number(v: Option<String>, what: &str) -> Result<u32, String> {
            v.ok_or(format!("{what} needs a value"))?
                .parse()
                .map_err(|_| format!("{what} is not a number"))
        }
        let mut it = argv;
        while let Some(arg) = it.next() {
            match arg.as_str() {
                "--device" => a.device = it.next().ok_or("--device needs a path")?.into(),
                "--fsync-ns" => a.fsync_ns = number(it.next(), "--fsync-ns")?,
                "--status-hz" => a.status_hz = number(it.next(), "--status-hz")?,
                "--us-period-ns" => a.us_period_ns = number(it.next(), "--us-period-ns")?,
                "--us-mask" => a.us_mask = number(it.next(), "--us-mask")?,
                "--can-bit-hz" => a.can_bit_hz = number(it.next(), "--can-bit-hz")?,
                "--imu-poll-ns" => a.imu_poll_ns = number(it.next(), "--imu-poll-ns")?,
                "--once" => a.once = true,
                "--list-topics" => a.list = true,
                _ => return Err(format!("unknown argument {arg}")),
            }
        }
        Ok(a)
    }
}

fn usage() -> &'static str {
    "usage: uno-daemon [--device PATH] [--fsync-ns N] [--status-hz N] [--us-period-ns N]
       [--us-mask N] [--can-bit-hz N] [--imu-poll-ns N] [--list-topics] [--once]"
}

/// Program the board's own generators, so the sources that produce data without being asked per
/// sample are running when the daemon starts. Each is optional: a value of 0 leaves that source
/// alone (or off), which is what a board with no ultrasonics or no CAN bus wants.
fn start_sources(args: &Args) {
    let dir = sysfs_dir(&args.device);
    let set = |attr: &str, value: String| {
        let path = format!("{dir}/{attr}");
        match std::fs::write(&path, value) {
            Ok(()) => true,
            Err(e) => {
                eprintln!("{path}: {e}");
                false
            }
        }
    };
    if args.us_period_ns > 0 {
        set("us_mask", format!("{:x}\n", args.us_mask));
        set("us_period_ns", format!("{}\n", args.us_period_ns));
    }
    if args.can_bit_hz > 0 {
        set("can_mask", "3ff\n".into());
        set("can_bit_hz", format!("{}\n", args.can_bit_hz));
    }
    if args.imu_poll_ns > 0 {
        set("imu_poll_ns", format!("{}\n", args.imu_poll_ns));
    }
}

/// The sysfs directory of the instance `device` names. The attributes belong to the misc device
/// itself, so they sit in the class entry rather than under `.../device/`.
fn sysfs_dir(device: &Path) -> String {
    let name = device.file_name().and_then(|s| s.to_str()).unwrap_or("");
    let n = name.trim_start_matches("uno_capture");
    format!("/sys/class/misc/uno_capture{n}")
}

/// One publisher per topic, created lazily: a topic nobody's data reaches never opens a ring.
struct Publishers {
    map: HashMap<&'static str, ShmPublisher>,
}

impl Publishers {
    fn new() -> Self {
        Self {
            map: HashMap::new(),
        }
    }

    fn send(&mut self, topic: Topic, bytes: &[u8]) -> Result<(), String> {
        let name = topic.name;
        if !self.map.contains_key(name) {
            let p = ShmPublisher::with_capacity(name, topic.service, RING_BYTES)
                .map_err(|e| format!("{name}: {e}"))?;
            self.map.insert(name, p);
        }
        match self.map.get_mut(name) {
            Some(p) => p.send_now(bytes).map_err(|e| format!("{name}: {e}")),
            None => Err(format!("{name}: the publisher vanished")),
        }
    }
}

/// Where the board's status goes. It is not in [`TOPICS`] because it is about the board rather
/// than about a sensor, so it takes the id after the last sensor topic.
fn status_topic() -> Topic {
    Topic {
        name: "uno.status",
        service: TOPICS[TOPICS.len() - 1].service + 1,
    }
}

/// What one batch of records produced.
#[derive(Default)]
struct Stats {
    published: u64,
    failed: u64,
    rejected: u64,
    unmapped: u64,
    per_source: HashMap<u8, u64>,
    last_error: Option<String>,
}

impl Stats {
    fn merge(&mut self, other: Stats) {
        self.published += other.published;
        self.failed += other.failed;
        self.rejected += other.rejected;
        self.unmapped += other.unmapped;
        for (s, n) in other.per_source {
            *self.per_source.entry(s).or_default() += n;
        }
        if other.last_error.is_some() {
            self.last_error = other.last_error;
        }
    }

    /// True when the batch carried nothing at all, which is how a closed device looks.
    fn is_empty(&self) -> bool {
        self.published == 0 && self.failed == 0 && self.rejected == 0 && self.unmapped == 0
    }

    fn line(&self) -> String {
        let mut sources: Vec<String> = self
            .per_source
            .iter()
            .map(|(s, n)| format!("{s}:{n}"))
            .collect();
        sources.sort();
        let mut s = format!(
            "published {} records ({} failed), rejected {}, unmapped {}; by source {}",
            self.published,
            self.failed,
            self.rejected,
            self.unmapped,
            sources.join(" ")
        );
        if let Some(e) = &self.last_error {
            s.push_str(&format!("\nlast error: {e}"));
        }
        s
    }
}

/// Read whole records from `dev`, publish each, and keep any partial record for the next call.
fn pump(
    dev: &mut File,
    buf: &mut Vec<u8>,
    pubs: &mut Publishers,
    chunk: &mut [u8],
) -> std::io::Result<Stats> {
    let mut batch = Stats::default();
    let n = dev.read(chunk)?;
    if n == 0 {
        return Ok(batch); // end of file: the device went away
    }
    buf.extend_from_slice(&chunk[..n]);
    let (events, leftover) = split_records(buf);
    for ev in &events {
        let ev = match ev {
            Ok(ev) => ev,
            Err(e) => {
                batch.rejected += 1;
                batch.last_error = Some(e.to_string());
                continue;
            }
        };
        let topic = match topic_for(ev) {
            Some(t) => t,
            None => {
                // Every documented source is in the table and the parser rejected the rest, so
                // this is a table bug; count it rather than dropping it silently.
                batch.unmapped += 1;
                batch.last_error = Some(format!("no topic for {}", ev.label()));
                continue;
            }
        };
        match pubs.send(topic, &payload(ev)) {
            Ok(()) => batch.published += 1,
            Err(e) => {
                batch.failed += 1;
                batch.last_error = Some(e);
            }
        }
        *batch.per_source.entry(ev.source).or_default() += 1;
    }
    // keep the tail; it is a record split across two reads
    buf.drain(..buf.len() - leftover);
    Ok(batch)
}

fn main() -> ExitCode {
    let args = match Args::parse(std::env::args().skip(1)) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("{e}\n{}", usage());
            return ExitCode::from(2);
        }
    };
    if args.list {
        for t in TOPICS {
            println!("{}\t{}", t.service, t.name);
        }
        return ExitCode::SUCCESS;
    }

    let mut dev = match File::open(&args.device) {
        Ok(f) => f,
        Err(e) => {
            eprintln!("{}: {e}", args.device.display());
            return ExitCode::FAILURE;
        }
    };

    if args.fsync_ns > 0 {
        let path = format!("{}/fsync_period_ns", sysfs_dir(&args.device));
        if let Err(e) = std::fs::write(&path, format!("{}\n", args.fsync_ns)) {
            eprintln!("{path}: {e}");
            return ExitCode::FAILURE;
        }
    }
    // Start what the board can produce by itself. The ultrasonic trigger generator and the CAN
    // receiver are both silent until programmed, and a consumer that subscribes and waits would
    // otherwise wait for ever on twelve ultrasonic topics and ten CAN topics that nothing drives.
    start_sources(&args);

    let mut pubs = Publishers::new();
    let mut buf: Vec<u8> = Vec::with_capacity(RECORD_BYTES * 2);
    let mut chunk = vec![0u8; RECORD_BYTES * BURST];

    if args.once {
        return match pump(&mut dev, &mut buf, &mut pubs, &mut chunk) {
            Ok(s) => {
                println!("{}", s.line());
                ExitCode::SUCCESS
            }
            Err(e) => {
                eprintln!("read: {e}");
                ExitCode::FAILURE
            }
        };
    }

    // SIGINT/SIGTERM through the middleware's own helper, so the daemon and the rest of a unomsg
    // system stop on the same signals.
    let stop = unomsg::install_sigint_stop();
    let stats = Arc::new(Mutex::new(Stats::default()));

    // A read blocks for as long as the board is quiet, so the reader owns the device and the main
    // thread only watches the stop flag. On a stop the process exits and a blocked read dies with
    // it; the summary covers everything published up to that point.
    let reader = {
        let stats = Arc::clone(&stats);
        std::thread::spawn(move || loop {
            match pump(&mut dev, &mut buf, &mut pubs, &mut chunk) {
                Ok(b) if b.is_empty() => break,
                Ok(b) => stats.lock().unwrap_or_else(|e| e.into_inner()).merge(b),
                Err(e) => {
                    eprintln!("read: {e}");
                    break;
                }
            }
        })
    };

    let status = if args.status_hz > 0 {
        let dir = sysfs_dir(&args.device);
        let stop = Arc::clone(&stop);
        Some(std::thread::spawn(move || {
            publish_status(&dir, args.status_hz, &stop)
        }))
    } else {
        None
    };

    while !stop.load(Ordering::Relaxed) && !reader.is_finished() {
        std::thread::sleep(TICK);
    }
    stop.store(true, Ordering::Relaxed);
    if let Some(h) = status {
        let _ = h.join();
    }
    println!("{}", stats.lock().unwrap_or_else(|e| e.into_inner()).line());
    ExitCode::SUCCESS
}

/// Publish the board's status at `hz`, until `stop`. The driver writes one `key value` per line.
fn publish_status(dir: &str, hz: u32, stop: &AtomicBool) {
    let topic = status_topic();
    let mut pub_ = match ShmPublisher::with_capacity(topic.name, topic.service, RING_BYTES) {
        Ok(p) => p,
        Err(e) => {
            eprintln!("{}: {e}", topic.name);
            return;
        }
    };
    let path = format!("{dir}/status");
    // Never zero: at more than 1000 Hz the integer division would give a zero period and this
    // thread would busy-loop; one millisecond is the most the board's SPI status read can keep up
    // with anyway.
    let period = Duration::from_millis((1000 / u64::from(hz.max(1))).max(1));
    let mut next = Instant::now();
    while !stop.load(Ordering::Relaxed) {
        match std::fs::read_to_string(&path) {
            Ok(text) => {
                if let Err(e) = pub_.send_now(text.as_bytes()) {
                    eprintln!("{}: {e}", topic.name);
                }
            }
            Err(e) => {
                // The board went away; nothing more to report about it.
                eprintln!("{path}: {e}");
                return;
            }
        }
        next += period;
        let now = Instant::now();
        if next > now {
            std::thread::sleep(next - now);
        } else {
            next = now;
        }
    }
}
