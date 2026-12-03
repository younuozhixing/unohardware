//! Bridge from the UNO capture board to unomsg topics.
//!
//! The capture board's FPGA produces 80-byte event records: UART bytes, GPIO edges, ultrasonic
//! echo times, camera frame starts and frame-sync pulses. The driver in `src/kernel` hands them
//! out on a character device. This library turns each record into a message on the middleware
//! topic that belongs to it, so a consumer subscribes to `unomsg` and never sees the wire format.
//!
//! What it deliberately does not do: invent sensor data. CAN frames, IMU samples and I2C reads
//! are behind FPGA pins the current RTL does not service (see `audit.md`); those topics are
//! published only when records of that source actually arrive.

pub mod decode;
pub mod topics;

pub use decode::{
    Event, RecordError, SRC_CAN, SRC_FRAME, SRC_GPIO, SRC_IMU, SRC_UART, SRC_ULTRASONIC,
};
pub use topics::{parse_payload, payload, topic_for, Topic, TOPICS};
