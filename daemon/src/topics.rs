//! Record source -> unomsg topic, and the payload each topic carries.
//!
//! One topic per sensor, not one per source class: unomsg rings are latest-wins per topic, which
//! is exactly the semantics a sensor stream wants (a slow consumer must not hold up the others,
//! and a fresh sample supersedes a stale one). A consumer subscribes to `uno.imu.0` and receives
//! that sensor only.
//!
//! Topic names are flat and stable. They use the `uno.` prefix so they cannot collide with the
//! middleware's own table (`ping`, `can`, `gyroscope`, ...). None of them is in the middleware's
//! TOML, so the daemon opens each ring with `ShmPublisher::with_capacity` and a service id from
//! the reserved block below. That keeps the daemon installable without editing another project's
//! configuration, which the middleware's header documents as the escape hatch for exactly this.

use crate::decode::{
    Event, FRAME_SYNC, NUM_CAMERAS, SRC_CAN, SRC_FRAME, SRC_GPIO, SRC_IMU, SRC_UART, SRC_ULTRASONIC,
};

/// Service ids the daemon owns. Chosen above the middleware's own range (its telemetry table
/// starts at 100 and its core topics sit at 0-9) and below the u16 ceiling.
pub const SERVICE_BASE: u16 = 0x554e; // "UN"
/// 8 UART + 10 CAN + 12 ultrasonic + 2 IMU + 12 frame + frame-sync + gpio = 46 topics.
pub const TOPIC_COUNT: u16 = 46;
/// 64 KiB is the middleware's floor; a record is 80 bytes, so a ring holds hundreds of them.
pub const RING_BYTES: u64 = 64 * 1024;

/// One topic: its name and the service id its ring is created under.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Topic {
    pub name: &'static str,
    pub service: u16,
}

impl Topic {
    const fn new(name: &'static str, index: u16) -> Self {
        Self {
            name,
            service: SERVICE_BASE + index,
        }
    }
}

/// Every topic the daemon can publish, in a fixed order so ids never move between builds.
pub const TOPICS: [Topic; TOPIC_COUNT as usize] = build_topics();

const fn build_topics() -> [Topic; TOPIC_COUNT as usize] {
    // `const` loops with an index are awkward here, so the table is written out. It is checked
    // against `TopicMap::for_event` by a test that walks every source and channel.
    let t: [Topic; 46] = [
        Topic::new("uno.uart.0", 0),
        Topic::new("uno.uart.1", 1),
        Topic::new("uno.uart.2", 2),
        Topic::new("uno.uart.3", 3),
        Topic::new("uno.uart.4", 4),
        Topic::new("uno.uart.5", 5),
        Topic::new("uno.uart.6", 6),
        Topic::new("uno.uart.7", 7),
        Topic::new("uno.can.0", 8),
        Topic::new("uno.can.1", 9),
        Topic::new("uno.can.2", 10),
        Topic::new("uno.can.3", 11),
        Topic::new("uno.can.4", 12),
        Topic::new("uno.can.5", 13),
        Topic::new("uno.can.6", 14),
        Topic::new("uno.can.7", 15),
        Topic::new("uno.can.8", 16),
        Topic::new("uno.can.9", 17),
        Topic::new("uno.us.0", 18),
        Topic::new("uno.us.1", 19),
        Topic::new("uno.us.2", 20),
        Topic::new("uno.us.3", 21),
        Topic::new("uno.us.4", 22),
        Topic::new("uno.us.5", 23),
        Topic::new("uno.us.6", 24),
        Topic::new("uno.us.7", 25),
        Topic::new("uno.us.8", 26),
        Topic::new("uno.us.9", 27),
        Topic::new("uno.us.10", 28),
        Topic::new("uno.us.11", 29),
        Topic::new("uno.imu.0", 30),
        Topic::new("uno.imu.1", 31),
        Topic::new("uno.frame.0", 32),
        Topic::new("uno.frame.1", 33),
        Topic::new("uno.frame.2", 34),
        Topic::new("uno.frame.3", 35),
        Topic::new("uno.frame.4", 36),
        Topic::new("uno.frame.5", 37),
        Topic::new("uno.frame.6", 38),
        Topic::new("uno.frame.7", 39),
        Topic::new("uno.frame.8", 40),
        Topic::new("uno.frame.9", 41),
        Topic::new("uno.frame.10", 42),
        Topic::new("uno.frame.11", 43),
        Topic::new("uno.fsync", 44),
        Topic::new("uno.gpio", 45),
    ];
    t
}

/// Resolve a record to its topic. `None` means the record has no topic: only a record the parser
/// already accepted can reach here, and every documented source is mapped, so `None` is a bug in
/// the table rather than bad data from the board.
pub fn topic_for(event: &Event) -> Option<Topic> {
    let index = match event.source {
        SRC_UART if event.channel < 8 => event.channel as u16,
        SRC_CAN if event.channel < 10 => 8 + event.channel as u16,
        SRC_ULTRASONIC if event.channel < NUM_CAMERAS => 18 + event.channel as u16,
        SRC_IMU if event.channel < 2 => 30 + event.channel as u16,
        SRC_FRAME if event.channel == FRAME_SYNC => 44,
        SRC_FRAME if event.channel < NUM_CAMERAS => 32 + event.channel as u16,
        SRC_GPIO => 45,
        _ => return None,
    };
    TOPICS.get(index as usize).copied()
}

/// What a subscriber receives. A fixed little-endian layout, so no codec is needed on either side
/// and the FPGA's timestamp is preserved exactly as the board produced it.
///
/// This is the *event* time. The middleware's own per-message timestamp is the host's monotonic
/// clock at publication, so a consumer gets both: when the board saw the event, and when this
/// host heard about it. They cannot be compared directly (different epochs), which is why the
/// board time travels in the payload rather than as the message timestamp.
///
/// ```text
/// offset  size  field
/// 0       8     timestamp_ns   the FPGA's free-running counter when the event completed
/// 8       1     source         UNO_SRC_*
/// 9       1     channel
/// 10      1     flags          UNO_FLAG_*
/// 11      1     len            bytes of data that follow
/// 12      4     id             source-specific: CAN arbitration id, UART id, 0 otherwise
/// 16      len   data
/// ```
///
/// `id` is carried because for CAN it is the arbitration id: without it a consumer cannot tell
/// which message a frame is, and two frames of different ids on one channel would be
/// indistinguishable.
///
/// This is deliberately not the 80-byte wire record: the wire record pads `data` to 64 bytes, and
/// a topic should carry what it means rather than the transport's padding.
pub const HEADER_BYTES: usize = 16;

pub fn payload(event: &Event) -> Vec<u8> {
    let data = event.payload();
    let mut out = Vec::with_capacity(HEADER_BYTES + data.len());
    out.extend_from_slice(&event.timestamp_ns.to_le_bytes());
    out.push(event.source);
    out.push(event.channel);
    out.push(event.flags);
    out.push(event.len);
    out.extend_from_slice(&event.id.to_le_bytes());
    out.extend_from_slice(data);
    out
}

/// The inverse of [`payload`], for consumers in tests and tools.
pub fn parse_payload(bytes: &[u8]) -> Option<Event> {
    if bytes.len() < HEADER_BYTES {
        return None;
    }
    let mut ts = [0u8; 8];
    ts.copy_from_slice(&bytes[..8]);
    let mut id = [0u8; 4];
    id.copy_from_slice(&bytes[12..16]);
    let (source, channel, flags, len) = (bytes[8], bytes[9], bytes[10], bytes[11]);
    if bytes.len() != HEADER_BYTES + len as usize || len as usize > crate::decode::DATA_MAX {
        return None;
    }
    // The same range check the wire parser applies: a consumer that indexes per-channel state must
    // never see a channel its source could not have produced, whatever was published.
    if !crate::decode::channel_ok(source, channel) {
        return None;
    }
    let mut data = [0u8; crate::decode::DATA_MAX];
    data[..len as usize].copy_from_slice(&bytes[HEADER_BYTES..]);
    Some(Event {
        timestamp_ns: u64::from_le_bytes(ts),
        source,
        channel,
        len,
        flags,
        id: u32::from_le_bytes(id),
        data,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ev(source: u8, channel: u8) -> Event {
        Event {
            timestamp_ns: 1,
            source,
            channel,
            len: 0,
            flags: 0,
            id: 0,
            data: [0u8; crate::decode::DATA_MAX],
        }
    }

    #[test]
    fn every_documented_source_and_channel_has_a_topic() {
        for ch in 0..8u8 {
            assert_eq!(
                topic_for(&ev(SRC_UART, ch)).map(|t| t.name),
                Some(TOPICS[ch as usize].name)
            );
        }
        for ch in 0..10u8 {
            assert!(topic_for(&ev(SRC_CAN, ch)).is_some(), "can {ch}");
        }
        for ch in 0..NUM_CAMERAS {
            assert!(topic_for(&ev(SRC_ULTRASONIC, ch)).is_some(), "us {ch}");
            assert!(topic_for(&ev(SRC_FRAME, ch)).is_some(), "frame {ch}");
        }
        for ch in 0..2u8 {
            assert!(topic_for(&ev(SRC_IMU, ch)).is_some(), "imu {ch}");
        }
        assert_eq!(
            topic_for(&ev(SRC_FRAME, FRAME_SYNC)).map(|t| t.name),
            Some("uno.fsync")
        );
        assert_eq!(
            topic_for(&ev(SRC_GPIO, 0)).map(|t| t.name),
            Some("uno.gpio")
        );
    }

    #[test]
    fn topic_names_and_service_ids_are_unique() {
        let mut names: Vec<&str> = TOPICS.iter().map(|t| t.name).collect();
        names.sort_unstable();
        let n = names.len();
        names.dedup();
        assert_eq!(names.len(), n, "duplicate topic name");
        let mut ids: Vec<u16> = TOPICS.iter().map(|t| t.service).collect();
        ids.sort_unstable();
        let n = ids.len();
        ids.dedup();
        assert_eq!(ids.len(), n, "duplicate service id");
    }

    #[test]
    fn table_order_matches_the_index_formula() {
        // The const table indexes offsets; this proves the two agree.
        assert_eq!(TOPICS[0].name, "uno.uart.0");
        assert_eq!(TOPICS[7].name, "uno.uart.7");
        assert_eq!(TOPICS[8].name, "uno.can.0");
        assert_eq!(TOPICS[17].name, "uno.can.9");
        assert_eq!(TOPICS[18].name, "uno.us.0");
        assert_eq!(TOPICS[29].name, "uno.us.11");
        assert_eq!(TOPICS[30].name, "uno.imu.0");
        assert_eq!(TOPICS[32].name, "uno.frame.0");
        assert_eq!(TOPICS[43].name, "uno.frame.11");
        assert_eq!(TOPICS[44].name, "uno.fsync");
        assert_eq!(TOPICS[45].name, "uno.gpio");
    }

    #[test]
    fn payload_round_trips_and_keeps_the_fpga_timestamp() {
        let mut e = ev(SRC_UART, 3);
        e.timestamp_ns = 0x0102_0304_0506_0708;
        e.len = 3;
        e.flags = crate::decode::FLAG_ERROR;
        e.data[..3].copy_from_slice(b"abc");
        let p = payload(&e);
        assert_eq!(p.len(), HEADER_BYTES + 3);
        let back = parse_payload(&p).unwrap();
        assert_eq!(back.timestamp_ns, e.timestamp_ns);
        assert_eq!(
            (back.source, back.channel, back.flags, back.len),
            (e.source, e.channel, e.flags, 3)
        );
        assert_eq!(&back.data[..3], b"abc");
    }

    #[test]
    fn payload_rejects_a_truncated_message() {
        assert!(parse_payload(&[0u8; 11]).is_none());
        let mut p = payload(&ev(SRC_UART, 0));
        p.push(0); // len says 0 but there is one extra byte
        assert!(parse_payload(&p).is_none());
    }

    #[test]
    fn payload_rejects_a_channel_or_source_out_of_range() {
        // bytes 8 and 9 are source and channel: a crafted payload with a channel the source cannot
        // carry is refused, not handed to a consumer that indexes per-channel state
        let mut p = payload(&ev(SRC_UART, 0));
        p[9] = 200;
        assert!(parse_payload(&p).is_none(), "UART channel 200");
        let mut p = payload(&ev(SRC_CAN, 0));
        p[8] = 99;
        assert!(parse_payload(&p).is_none(), "unknown source 99");
    }
}
