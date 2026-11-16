# uno-daemon

Bridges `/dev/uno_capture0` to `unomsg` topics. Every 80-byte event record the FPGA produces
becomes one message on the topic that belongs to its sensor, so a consumer subscribes and never
sees the wire format.

```
uno-daemon [--device PATH] [--fsync-ns N] [--status-hz N]
           [--us-period-ns N] [--us-mask N] [--can-bit-hz N] [--imu-poll-ns N]
           [--list-topics] [--once]
```

| Option | Meaning |
|---|---|
| `--device` | the character device, `/dev/uno_capture0` by default |
| `--fsync-ns` | camera frame-sync period, 0 leaves it off |
| `--status-hz` | how often the board's status goes to `uno.status`, 0 turns it off |
| `--us-period-ns` | start the ultrasonic trigger generator: one burst per period |
| `--us-mask` | which of the twelve ultrasonic channels to trigger (default all) |
| `--can-bit-hz` | CAN bit rate; also starts reception on channels 0–9 |
| `--imu-poll-ns` | repeat the last sensor SPI read at this rate |
| `--list-topics` | print the topic table and exit |
| `--once` | read one buffer and exit, for tests |

## Topics

One topic per sensor. unomsg rings are latest-wins per topic, which is what a sensor stream wants:
a slow consumer of one topic cannot hold up another, and a fresh sample supersedes a stale one.

| Topic | Service id | Source |
|---|---|---|
| `uno.uart.0` … `uno.uart.7` | 0x554e + 0–7 | `UNO_SRC_UART` |
| `uno.can.0` … `uno.can.9` | +8–17 | `UNO_SRC_CAN` |
| `uno.us.0` … `uno.us.11` | +18–29 | `UNO_SRC_ULTRASONIC` |
| `uno.imu.0`, `uno.imu.1` | +30–31 | `UNO_SRC_IMU` |
| `uno.frame.0` … `uno.frame.11` | +32–43 | `UNO_SRC_FRAME` |
| `uno.fsync` | +44 | frame-sync pulse (channel 255) |
| `uno.gpio` | +45 | `UNO_SRC_GPIO` |
| `uno.status` | +46 | the board's `status` attribute, at `--status-hz` |

None of these is in the middleware's own service table, so the daemon opens each ring with
`ShmPublisher::with_capacity` and a service id from its own reserved block. That keeps it
installable without editing another project's configuration.

## Payload

Fixed, little-endian, no codec on either side:

```text
offset  size  field
0       8     timestamp_ns   the FPGA's counter when the event completed
8       1     source         UNO_SRC_*
9       1     channel
10      1     flags          UNO_FLAG_* (CAN_EXT, CAN_FD, CAN_BRS, ERROR)
11      1     len            bytes of data that follow
12      4     id             CAN arbitration id, GPIO levels, echo time in ns, frame number
16      len   data
```

This is not the 80-byte wire record: that pads `data` to 64 bytes, and a topic should carry what it
means rather than the transport's padding.

### Two clocks

The middleware timestamps each message with the host's monotonic clock when it is published; the
payload carries the FPGA's event time. They are both useful and cannot be compared directly, which
is why the board's time travels in the payload rather than replacing the message timestamp.

## Building and testing

```sh
cargo build --offline
cargo test --offline
```

The crate depends on the `unomsg` facade of a sibling checkout (`../../unomsg-rs`); change the
path in `Cargo.toml` if that checkout moves. The tests start the real binary against a file of
synthetic records and check what a subscriber receives, so they cover the record layout, the topic
table and the middleware together.
