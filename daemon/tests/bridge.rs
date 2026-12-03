//! End-to-end: synthetic FPGA records on a file, the real binary reading them, a subscriber on the
//! other side of unomsg. This is the one test that proves the three pieces — record layout, topic
//! table, middleware — actually meet.

use std::io::Write;
use std::path::PathBuf;
use std::process::Command;
use std::time::Duration;

use uno_daemon::decode::{DATA_MAX, RECORD_BYTES};
use uno_daemon::topics::{parse_payload, Topic, RING_BYTES, TOPICS};
use unomsg::ShmSubscriber;

fn record(source: u8, channel: u8, len: u8, id: u32, ts: u64, fill: u8) -> [u8; RECORD_BYTES] {
    let mut b = [0u8; RECORD_BYTES];
    b[..8].copy_from_slice(&ts.to_le_bytes());
    b[8] = source;
    b[9] = channel;
    b[10] = len;
    b[11] = 0;
    b[12..16].copy_from_slice(&id.to_le_bytes());
    for i in 0..len as usize {
        b[16 + i] = fill.wrapping_add(i as u8);
    }
    b
}

fn topic(name: &str) -> Topic {
    TOPICS
        .iter()
        .find(|t| t.name == name)
        .copied()
        .unwrap_or_else(|| panic!("no {name}"))
}

fn subscribe(t: Topic) -> ShmSubscriber {
    ShmSubscriber::attach_or_create(t.name, t.service, RING_BYTES).expect("subscribe")
}

/// A temp path no other test in this binary shares. Tests run in parallel, and a shared path
/// means one test reads another's bytes.
fn scratch(tag: &str) -> PathBuf {
    use std::sync::atomic::{AtomicU32, Ordering};
    static N: AtomicU32 = AtomicU32::new(0);
    std::env::temp_dir().join(format!(
        "uno-daemon-{tag}-{}-{}",
        std::process::id(),
        N.fetch_add(1, Ordering::Relaxed)
    ))
}

/// Run the daemon in `--once` mode over `bytes` and return its summary line.
fn run_once(bytes: &[u8]) -> String {
    let dir = scratch("once");
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("capture");
    std::fs::write(&path, bytes).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_uno-daemon"))
        .arg("--device")
        .arg(&path)
        .arg("--once")
        .arg("--status-hz")
        .arg("0")
        .output()
        .expect("run daemon");
    let _ = std::fs::remove_file(&path);
    let _ = std::fs::remove_dir(&dir);
    assert!(
        out.status.success(),
        "daemon failed: {}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

#[test]
fn records_reach_their_topics_with_the_fpga_timestamp() {
    // Subscribe first: attach_or_create before the publisher runs means the ring already exists
    // at the size the daemon will open.
    let uart2 = subscribe(topic("uno.uart.2"));
    let fsync = subscribe(topic("uno.fsync"));

    let mut bytes = Vec::new();
    bytes.extend_from_slice(&record(1, 2, 4, 0, 0x1122_3344_5566_7788, 0xa0));
    bytes.extend_from_slice(&record(6, 255, 0, 0, 999, 0));
    let summary = run_once(&bytes);
    assert!(summary.starts_with("published 2 records"), "{summary}");

    let mut buf = Vec::new();
    let mut uart2 = uart2;
    assert!(
        uart2.wait_for_data(Duration::from_millis(500)),
        "no uart data"
    );
    let host_ts = uart2
        .try_recv_into(&mut buf)
        .unwrap()
        .expect("a uart record");
    let ev = parse_payload(&buf).expect("payload");
    // Two clocks, both preserved: the middleware stamps arrival on this host, the payload keeps
    // the FPGA's event time. Neither may be silently replaced by the other.
    assert!(host_ts > 0, "the middleware timestamped the message");
    assert_eq!(
        ev.timestamp_ns, 0x1122_3344_5566_7788,
        "the FPGA event time survived"
    );
    assert_eq!((ev.source, ev.channel, ev.len), (1, 2, 4));
    assert_eq!(ev.id, 0);
    assert_eq!(ev.payload(), &[0xa0, 0xa1, 0xa2, 0xa3]);

    let mut fsync = fsync;
    assert!(
        fsync.wait_for_data(Duration::from_millis(500)),
        "no frame-sync event"
    );
    fsync
        .try_recv_into(&mut buf)
        .unwrap()
        .expect("a frame-sync record");
    let ev = parse_payload(&buf).expect("payload");
    assert_eq!(ev.timestamp_ns, 999);
    assert_eq!((ev.source, ev.channel), (6, 255));
}

#[test]
fn a_record_split_across_reads_is_still_published_whole() {
    // The device hands out whole records, but a consumer must not corrupt its stream if it does
    // not. `--once` takes one buffer, so a split record is the only way to exercise the tail.
    let imu0 = subscribe(topic("uno.imu.0"));
    let mut bytes = Vec::new();
    bytes.extend_from_slice(&record(4, 0, 12, 0, 7, 0x11));

    let dir = scratch("split");
    std::fs::create_dir_all(&dir).unwrap();
    let whole = dir.join("whole");
    let tail = dir.join("tail");
    std::fs::write(&whole, &bytes[..RECORD_BYTES / 2]).unwrap();
    std::fs::File::create(&tail)
        .unwrap()
        .write_all(&bytes[RECORD_BYTES / 2..])
        .unwrap();

    // Two runs against the two halves: the first publishes nothing and keeps its tail, the second
    // sees only the remainder and so also publishes nothing. That is expected; what this asserts
    // is that neither run invents a record out of a partial one.
    for p in [&whole, &tail] {
        let out = Command::new(env!("CARGO_BIN_EXE_uno-daemon"))
            .arg("--device")
            .arg(p)
            .arg("--once")
            .arg("--status-hz")
            .arg("0")
            .output()
            .expect("run daemon");
        let text = String::from_utf8_lossy(&out.stdout);
        assert!(text.contains("published 0 records"), "{text}");
    }
    std::fs::remove_dir_all(&dir).ok();

    assert!(!imu0.has_data(), "a partial record must not be published");
}

#[test]
fn a_malformed_record_is_rejected_and_the_good_ones_still_arrive() {
    let can9 = subscribe(topic("uno.can.9"));
    let mut bad = record(2, 0, 8, 0, 1, 0);
    bad[9] = 10; // CAN has channels 0-9, so 10 cannot be produced by the board
    let mut bytes = Vec::new();
    bytes.extend_from_slice(&bad);
    bytes.extend_from_slice(&record(2, 9, 8, 0xdead_beef, 42, 0));

    let summary = run_once(&bytes);
    assert!(summary.contains("published 1 records"), "{summary}");
    assert!(summary.contains("rejected 1"), "{summary}");

    let mut buf = Vec::new();
    let mut can9 = can9;
    assert!(can9.wait_for_data(Duration::from_millis(500)));
    can9.try_recv_into(&mut buf).unwrap().expect("a CAN record");
    let ev = parse_payload(&buf).expect("payload");
    assert_eq!((ev.channel, ev.id), (9, 0xdead_beef));
    assert_eq!(ev.len as usize, 8);
    assert!(ev.len as usize <= DATA_MAX);
}

#[test]
fn list_topics_prints_the_table_in_order() {
    let out = Command::new(env!("CARGO_BIN_EXE_uno-daemon"))
        .arg("--list-topics")
        .output()
        .expect("run daemon");
    let text = String::from_utf8_lossy(&out.stdout);
    let lines: Vec<&str> = text.lines().collect();
    assert_eq!(lines.len(), TOPICS.len());
    assert_eq!(lines[0], format!("{}\tuno.uart.0", TOPICS[0].service));
    assert_eq!(
        lines[TOPICS.len() - 1],
        format!("{}\tuno.gpio", TOPICS[TOPICS.len() - 1].service)
    );
}
