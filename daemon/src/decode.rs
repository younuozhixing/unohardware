//! The 80-byte event record of `src/include/uno_capture.h`, parsed safely.
//!
//! `struct uno_event` is emitted little-endian on the wire, the same layout the FPGA builds in
//! `rtl/uno_core.v`: a 64-bit timestamp, then `source`, `channel`, `len`, `flags`, a 32-bit `id`
//! and 64 data bytes. The driver validates records before they reach user space; this parser
//! revalidates anyway, because a consumer outside the kernel must not trust the bytes it is given.

/// Record sources, matching `UNO_SRC_*` in the driver's header.
pub const SRC_UART: u8 = 1;
pub const SRC_CAN: u8 = 2;
pub const SRC_ULTRASONIC: u8 = 3;
pub const SRC_IMU: u8 = 4;
pub const SRC_GPIO: u8 = 5;
pub const SRC_FRAME: u8 = 6;

/// `UNO_FRAME_SYNC`: the channel a frame-sync record carries.
pub const FRAME_SYNC: u8 = 255;
/// `UNO_NUM_CAMERAS`.
pub const NUM_CAMERAS: u8 = 12;

pub const DATA_MAX: usize = 64;
pub const RECORD_BYTES: usize = 80;

pub const FLAG_CAN_EXT: u8 = 0x01;
pub const FLAG_CAN_FD: u8 = 0x02;
pub const FLAG_CAN_BRS: u8 = 0x04;
/// This board sent the frame, and another node acknowledged it.
pub const FLAG_CAN_TX: u8 = 0x08;
pub const FLAG_ERROR: u8 = 0x80;

/// One validated record.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Event {
    pub timestamp_ns: u64,
    pub source: u8,
    pub channel: u8,
    pub len: u8,
    pub flags: u8,
    pub id: u32,
    pub data: [u8; DATA_MAX],
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecordError {
    /// The slice is not exactly one record.
    Length(usize),
    /// `source` is not one of the documented values.
    Source(u8),
    /// `len` claims more data than the record holds.
    Len(u8),
    /// `channel` is outside the range the source documents.
    Channel { source: u8, channel: u8 },
}

impl std::fmt::Display for RecordError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            RecordError::Length(n) => write!(f, "record is {n} bytes, expected {RECORD_BYTES}"),
            RecordError::Source(s) => write!(f, "unknown record source {s}"),
            RecordError::Len(l) => write!(f, "length {l} exceeds {DATA_MAX} data bytes"),
            RecordError::Channel { source, channel } => {
                write!(f, "source {source} cannot carry channel {channel}")
            }
        }
    }
}

impl std::error::Error for RecordError {}

/// The channel ranges `src/include/uno_capture.h` documents for each source. A record outside its
/// source's range is rejected rather than published: a consumer that indexes a per-channel array
/// with `channel` must never see a value the source could not have produced.
pub fn channel_ok(source: u8, channel: u8) -> bool {
    match source {
        SRC_UART => channel <= 7,
        SRC_CAN => channel <= 9,
        SRC_ULTRASONIC => channel < NUM_CAMERAS,
        SRC_FRAME => channel < NUM_CAMERAS || channel == FRAME_SYNC,
        SRC_IMU => channel <= 1,
        SRC_GPIO => channel == 0,
        _ => false,
    }
}

fn u32_at(b: &[u8; RECORD_BYTES], at: usize) -> u32 {
    u32::from_le_bytes([b[at], b[at + 1], b[at + 2], b[at + 3]])
}

fn u64_at(b: &[u8; RECORD_BYTES], at: usize) -> u64 {
    u64::from_le_bytes([
        b[at],
        b[at + 1],
        b[at + 2],
        b[at + 3],
        b[at + 4],
        b[at + 5],
        b[at + 6],
        b[at + 7],
    ])
}

impl Event {
    /// Parse one record. The layout is `timestamp(8) source(1) channel(1) len(1) flags(1)
    /// id(4) data(64)`, which is 80 bytes with no padding.
    pub fn parse(bytes: &[u8]) -> Result<Self, RecordError> {
        if bytes.len() != RECORD_BYTES {
            return Err(RecordError::Length(bytes.len()));
        }
        let mut b = [0u8; RECORD_BYTES];
        b.copy_from_slice(bytes);
        let (source, channel, len, flags) = (b[8], b[9], b[10], b[11]);
        if !(SRC_UART..=SRC_FRAME).contains(&source) {
            return Err(RecordError::Source(source));
        }
        if len as usize > DATA_MAX {
            return Err(RecordError::Len(len));
        }
        if !channel_ok(source, channel) {
            return Err(RecordError::Channel { source, channel });
        }
        let mut data = [0u8; DATA_MAX];
        data[..len as usize].copy_from_slice(&b[16..16 + len as usize]);
        Ok(Event {
            timestamp_ns: u64_at(&b, 0),
            source,
            channel,
            len,
            flags,
            id: u32_at(&b, 12),
            data,
        })
    }

    /// The bytes this event carried, and no more.
    pub fn payload(&self) -> &[u8] {
        &self.data[..self.len as usize]
    }

    /// A short name for logging: `uart3`, `can2`, `us5`.
    pub fn label(&self) -> String {
        let s = match self.source {
            SRC_UART => "uart",
            SRC_CAN => "can",
            SRC_ULTRASONIC => "us",
            SRC_IMU => "imu",
            SRC_GPIO => "gpio",
            SRC_FRAME if self.channel == FRAME_SYNC => "fsync",
            SRC_FRAME => "frame",
            _ => "?",
        };
        format!("{s}{}", self.channel)
    }
}

/// Split a byte buffer into whole records, leaving a trailing partial record alone. The device
/// hands out whole records, but a short read is possible; the caller keeps the remainder.
pub fn split_records(mut buf: &[u8]) -> (Vec<Result<Event, RecordError>>, usize) {
    let mut out = Vec::with_capacity(buf.len() / RECORD_BYTES);
    while buf.len() >= RECORD_BYTES {
        out.push(Event::parse(&buf[..RECORD_BYTES]));
        buf = &buf[RECORD_BYTES..];
    }
    (out, buf.len())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(source: u8, channel: u8, len: u8, flags: u8, id: u32, ts: u64) -> [u8; RECORD_BYTES] {
        let mut b = [0u8; RECORD_BYTES];
        b[..8].copy_from_slice(&ts.to_le_bytes());
        b[8] = source;
        b[9] = channel;
        b[10] = len;
        b[11] = flags;
        b[12..16].copy_from_slice(&id.to_le_bytes());
        // A deliberately wrong `len` is a valid test input; fill only what fits.
        for i in 0..(len as usize).min(DATA_MAX) {
            b[16 + i] = i as u8;
        }
        b
    }

    #[test]
    fn parses_the_layout_the_fpga_builds() {
        let e = Event::parse(&record(SRC_UART, 3, 1, 0, 0, 1234)).unwrap();
        assert_eq!(
            (e.source, e.channel, e.len, e.timestamp_ns),
            (SRC_UART, 3, 1, 1234)
        );
        assert_eq!(e.payload(), &[0]);
        assert_eq!(e.label(), "uart3");
    }

    #[test]
    fn rejects_wrong_length() {
        assert_eq!(
            Event::parse(&[0u8; 79]).unwrap_err(),
            RecordError::Length(79)
        );
        assert_eq!(
            Event::parse(&[0u8; 81]).unwrap_err(),
            RecordError::Length(81)
        );
    }

    #[test]
    fn rejects_impossible_records() {
        assert_eq!(
            Event::parse(&record(0, 0, 0, 0, 0, 0)).unwrap_err(),
            RecordError::Source(0)
        );
        assert_eq!(
            Event::parse(&record(9, 0, 0, 0, 0, 0)).unwrap_err(),
            RecordError::Source(9)
        );
        assert_eq!(
            Event::parse(&record(SRC_UART, 8, 0, 0, 0, 0)).unwrap_err(),
            RecordError::Channel {
                source: SRC_UART,
                channel: 8
            }
        );
        assert_eq!(
            Event::parse(&record(SRC_CAN, 10, 0, 0, 0, 0)).unwrap_err(),
            RecordError::Channel {
                source: SRC_CAN,
                channel: 10
            }
        );
        assert_eq!(
            Event::parse(&record(SRC_ULTRASONIC, 12, 0, 0, 0, 0)).unwrap_err(),
            RecordError::Channel {
                source: SRC_ULTRASONIC,
                channel: 12
            }
        );
        assert_eq!(
            Event::parse(&record(SRC_FRAME, 12, 0, 0, 0, 0)).unwrap_err(),
            RecordError::Channel {
                source: SRC_FRAME,
                channel: 12
            }
        );
        assert_eq!(
            Event::parse(&record(SRC_GPIO, 1, 0, 0, 0, 0)).unwrap_err(),
            RecordError::Channel {
                source: SRC_GPIO,
                channel: 1
            }
        );
    }

    #[test]
    fn the_frame_sync_channel_is_valid_only_for_frames() {
        assert!(Event::parse(&record(SRC_FRAME, FRAME_SYNC, 0, 0, 0, 0)).is_ok());
        assert!(Event::parse(&record(SRC_ULTRASONIC, FRAME_SYNC, 0, 0, 0, 0)).is_err());
    }

    #[test]
    fn rejects_len_past_the_buffer() {
        assert_eq!(
            Event::parse(&record(SRC_CAN, 0, 65, 0, 0, 0)).unwrap_err(),
            RecordError::Len(65)
        );
    }

    #[test]
    fn splits_records_and_keeps_a_partial_tail() {
        let mut buf = Vec::new();
        buf.extend_from_slice(&record(SRC_UART, 1, 2, 0, 0, 1));
        buf.extend_from_slice(&record(SRC_FRAME, FRAME_SYNC, 0, 0, 7, 2));
        buf.extend_from_slice(&[0u8; 10]);
        let (events, leftover) = split_records(&buf);
        assert_eq!(leftover, 10);
        assert_eq!(events.len(), 2);
        assert_eq!(events[0].as_ref().unwrap().channel, 1);
        assert_eq!(events[1].as_ref().unwrap().id, 7);
    }
}
