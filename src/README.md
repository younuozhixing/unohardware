# Linux drivers

Five out-of-tree kernel modules for the compute board's Linux, plus the register map they share with the FPGA.

**Nothing here has run on hardware.** All five modules compile without warnings (`W=1`, sparse) against Linux 5.15 and 7.0 headers on arm64, and pass the kernel's `checkpatch.pl --strict` except for its advice against version checks, which an out-of-tree module for two kernels needs. The 5.15 build matters because that is the kernel of the IMDT IM-SOM-8553's BSP (Qualcomm C8550).

| Path | What it is |
|---|---|
| `include/uno_capture.h` | FPGA register map, SPI protocol and the 80-byte event record. The contract between driver and FPGA |
| `kernel/uno_capture.c` | SPI driver for the capture-board FPGA |
| `kernel/uno_dump.c` | User-space example: prints event records |
| `include/uno_capture_tap.h` | What `uno_capture` offers other kernel drivers: a share of one source's records, and CAN control |
| `include/uno_compat.h` | The kernel-version boundaries the five modules share — remove and probe callback shapes, `netif_rx` — in one place, for the 5.15 BSP kernel and current kernels |
| `kernel/uno_can.c` | The ten CAN channels as SocketCAN interfaces, classic CAN |
| `kernel/uno_tty.c` | The eight UARTs as tty devices, `ttyUNO0`-`ttyUNO7` |
| `gmsl/uno_max96724.c` | MAX96724 deserializer on the GMSL2 adapter cards (4 and 12 cameras) |
| `gmsl/uno_max20087.c` | MAX20087 camera power protector on the same cards: per-camera switch, current, voltage, faults |
| `dts/unobox.dtso` | Device-tree overlay for the module: capture FPGA, USB-C controller, VBUS switch, PPS, fan. Generated; compiles; not tried |
| `os/` | The minimal Buildroot system that builds the userland, installs these modules and loads them at boot; see `os/README.md` |

## Build

```
make -C src KDIR=/path/to/kernel/build                            # build the five modules
make -C src KDIR=/path/to/kernel/build modules_install \
     INSTALL_MOD_PATH=/mnt/root                                   # install them into an image's root
gcc -Isrc/include -o uno_dump src/kernel/uno_dump.c               # the event-record example
```

The kernel-version boundaries the five modules share live in `include/uno_compat.h`: a callback
that changes shape between the 5.15 BSP kernel and a current one is written once there, not in each
driver. The top-level `make drivers-docker` and `make drivers-mainline` build the modules against
the two header images (5.15 and 7.0); `os/` builds the same modules into a minimal arm64 system,
see `os/README.md`.

## `uno_capture` (capture board)

- **`/dev/uno_captureN`**: `read()` returns whole `struct uno_event` records (UART bytes, CAN frames, ultrasonic echoes, IMU samples, GPIO edges, camera frame starts), each stamped by the FPGA's nanosecond counter. `write()` sends one record. A UART record is `source` `UNO_SRC_UART`, `channel` 0-7, 1 to 64 bytes, 8N1 at the channel's bit rate like its receiver; on channels 4-7 the FPGA holds the RS-485 driver enabled for exactly the record, and that channel's receiver is off for that long (DE and RE# are one net). A CAN record is `UNO_SRC_CAN`, `channel` 0-9, the identifier in `id`, `UNO_FLAG_CAN_EXT` for 29 bits, up to 8 bytes: a classic data frame, which fails with `-ECOMM` when no node acknowledges it, `-ENETDOWN` while CAN is off. `write()` returns when the record is out (`-ETIMEDOUT` if the FPGA is still sending), so writers do not interleave. Any other record is refused with `-EOPNOTSUPP`. `poll()` works. One reader at a time.
- **GPIO chip**: GPIO0-7 on J4.
- **Three I2C adapters**: camera I2C bus 0 and 1 on J2, and bus 2 for the on-board sensors. At load the driver probes an adapter card's five possible addresses on bus 0 and creates the ones that answer: identity EEPROM (0x57), up to three deserializers (0x27, 0x2e, 0x4e on the 12-camera card), up to three camera power protectors (0x28, 0x29, 0x2a), I2C multiplexer (0x70 on the HDMI card). On bus 2 it always creates the magnetometer (BMM350, 0x14) and the barometer (BMP581, 0x47).
- **sysfs** on the SPI device: `sensor_power` (the +5V_SENS switch), `fsync_period_ns` (camera frame-sync period, 0 = off), `status` (sensor fault, adapter present, PPS present, dropped records), `time_ns`, and `card` — the adapter card's identity from its EEPROM at 0x57 (`gmsl12 rev 2 serial 00001234`, `unknown` when the block does not check, `none` with no card); and for the sources the FPGA runs by itself:
  - `us_period_ns`, `us_width_ns`, `us_mask` — the ultrasonic trigger generator. One burst every period, that wide, on the masked channels; the echoes then arrive as `UNO_SRC_ULTRASONIC` records with the round trip in the record's id. `us` prints all three.
  - `can_bit_hz` — sets the CAN bit rate and starts reception on the enabled channels (the divider is derived from the board's 25 MHz); `can_mask` chooses channels 0-9, and `can_listen` which of them only listen (all ten after reset: a listening channel drives nothing, not even an acknowledge).
  - `uart_baud` — each UART's bit rate, 115200 at load: `echo "4 9600" > uart_baud`. Any rate from 382 baud to 3 Mbaud that 25 MHz divides to within 2 %.
  - `led` — the status LED; `sensor_int` — the levels of the four sensor interrupt lines (IMU, magnetometer, barometer, J3 IMU).
  - `sensor_spi` — one register-programmed SPI transfer to an IMU port: `echo "0 0 6 0x2f" > sensor_spi` reads six bytes from register 0x2f on port 0 (the on-board IMU), and reading the attribute returns them as hex. Writes carry their payload after the header. `imu_poll_ns` repeats the last read, and each one becomes an `UNO_SRC_IMU` record.
- On load: cameras out of reset, CAN transceivers active, sensor power **off** until `sensor_power` is written. On unload or shutdown: sensors off, CAN in standby, cameras in reset.
- **SPI clock** is clamped to 5 MHz (the FPGA samples SCLK with its 25 MHz clock); a higher `spi-max-frequency` in the device tree logs a warning and is lowered.

## `uno_max96724` (GMSL2 adapter)

Configures the deserializer as both GMSL2 cards are wired: four GMSL2 coax links merged onto the two lanes of CSI-2 port A (DA0, DA1, CKA), camera n on virtual channel n. Link n goes to video pipe n, and every pipe to CSI-2 controller 1, which drives port A in the chip's 2 x 4 mode. The 12-camera card has three of these chips, one per camera port, so camera 4p + v is virtual channel v on port p, which is what `UNO_NUM_CAMERAS` in the header already says.

- Registers as a V4L2 sub-device; `links_locked` in sysfs shows which cameras have locked. On Linux 6.1 and later `get_frame_desc` tells the receiver which virtual channels carry a camera.
- Defaults are four cameras, RAW10, 1500 Mbps per lane (four 1080p30 RAW10 cameras need about 1.35 Gbps per lane). The properties `uno,links`, `uno,csi-mbps-per-lane` and `uno,csi-data-type` override them. The rate is capped at 1500 Mbps because above that D-PHY needs skew calibration, which the driver does not set up.
- `uno,merged = <0>` selects four separate 2-lane ports instead (link n to controller n to PHY n, 400 Mbps). No UNO card is wired that way.
- `make gmsl-test` builds this file for user space, unmodified, runs its probe against a chip made of memory and checks the registers it leaves: PHY mode, lane count, rates, each pipe's destination and virtual channel, that nothing outside port A is written, and that bad properties are refused. It proves the driver does what this section says. It cannot prove the register map, which is ADI's.

## `uno_max20087` (camera power)

One MAX20087 feeds four cameras over their coax; the 12-camera card has three. The chip powers every output by itself after reset, so cameras come up without this driver. What it adds is what a camera that does not answer needs. It is a hwmon device (`sensors` shows it):

| Attribute | Meaning |
|---|---|
| `curr1_input` … `curr4_input` | current of each output, 3 mA per count |
| `in2_input` … `in5_input` | voltage of each output, 70 mV per count |
| `in2_enable` … `in5_enable` | write 0 then 1 to power-cycle one camera |
| `in0_input`, `in1_input` | VIN (the 12 V camera rail) and VDD (3.3 V) |
| `*_min_alarm`, `*_max_alarm`, `currN_crit_alarm` | undervoltage, overvoltage, overcurrent; read 1 once per event |
| `faults` | every fault since the last read, by name: `cam5:overcurrent cam5:undervoltage`, or `none` |

- Labels say which camera an output feeds: the chip at 0x28 is `cam0`–`cam3`, 0x29 `cam4`–`cam7`, 0x2a `cam8`–`cam11`. `uno,first-camera` overrides that; `uno,outputs` is the mask powered at load (all four by default).
- The chip clears a latched fault when its register is read, and one register holds two cameras' faults. The driver keeps what it has read, so reading one camera's alarm never loses another's.
- Registers, bit fields and scale factors are from ADI's MAX20086–MAX20089 data sheet (Tables 2 to 9). Mainline's `max20086-regulator` covers the family as regulators but reads neither the ADC nor the fault registers.
- `make gmsl-test` runs it against a model of the chip written from the same data sheet (56 checks; it fails on each of six seeded faults). That shows the driver does what the data sheet describes. It says nothing about a real chip. The data sheet gives no ADC conversion time; the driver polls for up to about 50 ms and returns `-ETIMEDOUT` after that.

## `uno_can` (SocketCAN)

```
ip link set unocan0 up type can bitrate 500000
candump -H unocan0
```

`uno_capture` creates a platform device `uno-can`; this driver binds to it, takes a copy of every CAN record through `uno_capture_tap()` and delivers each frame on the interface of its channel, `unocan0` to `unocan9`. `candump`, `cantools` and python-can then work without knowing the board. The records still reach `/dev/uno_captureN`.

What the hardware sets, and the driver says plainly:

- **Classic CAN, sent and received.** `cansend unocan2 123#1122` sends a data frame; the interface acknowledges what it receives. A CAN FD frame on the bus arrives as an error record and is counted in `rx_errors`; a remote frame cannot be sent and is counted in `tx_dropped`.
- **One frame at a time for the whole board.** A frame goes to the FPGA over SPI and the driver waits for it, so the ten channels share a few hundred frames a second between them.
- **No error frames, no error counters.** The FPGA tries a frame sixteen times, giving way in arbitration, and then gives it up: `tx_errors` and `tx_aborted_errors` count a frame no node acknowledged. An interface never goes error-passive or bus-off, and never holds a bus down.
- **`listen-only on`** (`ip link set unocan3 type can bitrate 500000 listen-only on`) makes a channel drive nothing at all.
- **One bit rate for all ten channels:** the FPGA has one divider. The first interface brought up sets it; a different rate on another is refused with `-EBUSY` until all are down. The rates offered are the ones 25 MHz divides into exactly: 10, 20, 50, 100, 125, 250, 500 and 1000 kbit/s.
- **Remote frames** arrive as data frames of length 0: the record has no flag for them.
- **Timestamps:** each frame's hardware timestamp (`candump -H`) is the FPGA's nanosecond counter when the frame ended, the same clock as the camera frame-sync records. It is not system time.
- A frame this board sent also reaches `/dev/uno_captureN`, marked `UNO_FLAG_CAN_TX`.
- `can_bit_hz`, `can_mask` and `can_listen` in sysfs, and `uno-daemon --can-bit-hz`, write the same two registers. Use the interfaces or those, not both.

`make cosim` now builds `uno_can.c` with `uno_capture.c` and checks the whole path: frames sent into the FPGA logic's CAN pins come out as network frames on the right interface with the right identifier, length, data and timestamp; a second bit rate is refused; an interface that is down gets nothing; unbinding removes every interface.

## `uno_tty` (UARTs as ttys)

```
stty -F /dev/ttyUNO0 raw 115200
cat /dev/ttyUNO0
printf 'AT\r\n' > /dev/ttyUNO4      # channel 4: RS-485
```

`uno_capture` creates a platform device `uno-tty`; this driver binds to it, registers eight tty devices (`ttyUNO0` to `ttyUNO7`) and takes a copy of every UART record through `uno_capture_tap()`, delivering each channel's bytes to its tty. Channels 0-3 are RS-232, 4-7 RS-485 half duplex; on 4-7 the FPGA holds the driver enabled for exactly the bytes of one record and turns that channel's receiver off for as long, so the channel does not hear itself. The records still reach `/dev/uno_captureN`, with their FPGA timestamps; the tty path carries bytes only.

- **Bit rate** is the FPGA's divisor, set through `uno_capture`'s `uart_baud` attribute and shared with the character device. The tty's termios speed is not wired to the hardware and is ignored.
- **Writes** go out in records of at most 64 bytes; a write waits for each record to leave the FPGA, and shares the board's one transmit path with CAN frames.
- **No hardware flow control, no break, no parity:** 8N1 is what the FPGA does.
- `make cosim` builds `uno_tty.c` too and checks the path: a tty write goes out on the looped-back channel and comes back into that channel's tty, and closing it removes it.

## Every active part, and what drives it

"Simulated" means the unmodified driver ran against the FPGA logic or a model of the chip (`make cosim`, `make gmsl-test`); nothing has run on a board.

| Board | Part | Driven by | State |
|---|---|---|---|
| Capture | AMD Artix-7 XC7A100T-2CSG324I FPGA | `rtl/` (its `.xdc` pin constraints are `capture-board/uno_capture.xdc`) and `uno_capture` | simulated; not synthesised |
| Capture | its supplies (3 x TPS62823) and configuration | `uno_capture`: `power-gpios`, `pgood-gpios`, `program-gpios`, `done-gpios` | simulated. Without these the board stays off: CAPT_PWR_EN is pulled low |
| Capture | Winbond W25Q128 flash | the FPGA loads from it by itself | **no way to write a new image from Linux**; JTAG only |
| Capture | 5 x TCAN1046 (ten CAN buses) | `uno_can`: `unocan0`-`unocan9`, send and receive | simulated; classic CAN, one bit rate for all ten |
| Capture | 2 x TRSF3232 (UART 0-3), 4 x THVD1420 (UART 4-7, RS-485) | `uno_tty`: `ttyUNO0`-`ttyUNO7`; `uno_capture` records and `write()` also work | simulated; 8N1, any common rate per channel (`uart_baud`); no hardware flow control |
| Capture | 4 x SN74LV8T245 (twelve ultrasonic sensors) | `uno_capture`: trigger generator, echo records | simulated |
| Capture | TDK ICM-45686 and the IMU on J3 | `uno_capture`: `sensor_spi`, `imu_poll_ns`, raw records, `sensor_int` | raw bytes; **no IIO driver and no scaling** — its register map has to come from TDK's data sheet, which is not in this repository |
| Capture | Bosch BMM350, BMP581 | I2C devices on the sensor bus | **no driver in Linux 5.15; their register maps are not in this repository, so none is written here** |
| Capture | TPS2553 sensor supply, GPIO0-7, LED, PPS out | `uno_capture`: `sensor_power`, `status`, GPIO chip, `led`; `pps-gpio` | simulated |
| GMSL2 cards | MAX96724 (1 or 3) | `uno_max96724` | against a register model |
| GMSL2 cards | MAX20087 (1 or 3) | `uno_max20087` (hwmon) | against a register model |
| All cards | ST M24C02 identity EEPROM | mainline `at24`, device created by `uno_capture`; `uno_capture`'s `card` attribute reads the identity block directly | not tried on hardware |
| HDMI card | TCA9546A multiplexer | mainline `pca954x`, device created by `uno_capture` | not tried |
| HDMI card | 4 x SN65DPHY440, 4 x TPS2553 | none: strap-configured, always on | no software |
| Cameras | GMSL2 serializers and image sensors; HDMI sources | none here | **camera drivers are the module BSP's and the camera maker's** |
| Compute | onsemi FUSB302B, TPS2553 VBUS switch | mainline `fusb302`, `regulator-fixed` (`dts/unobox.dtso`) | not tried; address 0x22 to confirm against the data sheet |
| Compute | fan (Q2) | mainline `pwm-fan` (`dts/unobox.dtso`) | not tried |
| Compute | u-blox MAYA-W261 (NXP IW611) | the BSP's SDIO and UART; NXP's driver | **not in these sources** |
| Compute | Axelera accelerator on J12 | Axelera's driver and SDK | not in these sources |
| Compute | LM74700, 3 x TPS54560, 2 x TPS62823 | none: no software interface | |
| Module | IMDT IM-SOM-8553 | IMDT's BSP | |

`make gmsl-test` runs on the host, without a container: the deserializer passes 179 checks and the power protector 56, all against register models. `make cosim` and `make rtl` need the `uno-kbuild22` and `uno-rtl` images.

`dts/unobox.dtso` is generated from the module's pin table (`tools/som.py`) and compiles (`make dts`). Its GPIO numbers are the board's; its four controller labels are placeholders for the BSP's, which these sources do not have.

## What is missing

1. **Synthesis and hardware.** `rtl/` implements the register map this driver speaks and is simulated against it, but it has not been synthesised for the device or run on a board. Nothing in these drivers has run on hardware.
2. **Video capture.** There is no V4L2 capture driver for the four CSI-2 streams, which in any case bypass the FPGA and go to the processor's own camera inputs.
3. **Camera side.** GMSL serializers and image sensors need their own drivers. The MAX96724 driver assumes each serializer sends on its default pipe Z, on virtual channel 0.
4. **HDMI card.** It needs no driver of its own (retimers are strap-configured; Linux's `pca954x` handles the multiplexer), but camera sensor drivers are still needed.
5. **CAN FD, error frames and remote frames.** The FPGA sends and receives classic data frames only (CAN FD needs a Bosch licence), keeps no error counters and sends no error frames; one frame at a time for all ten channels.
6. **Interrupt from the power protectors.** `POC_INT_N` ends at a pull-up on the cards, so camera power faults are polled through `faults` and the alarms, not signalled.
7. **Deserializer addresses.** 0x27 on the 4-camera card, 0x27 / 0x2e / 0x4e on the 12-camera card, which the boards set with 10 k from CFG0 to ground (ADI data sheet, Table 7). The driver probes all three on every card.

## Hardware this code matches (28 Dec)

`make boards` fails if the driver constants disagree with the board data, and `make test` proves that check trips.

| Driver | Board fact | Checked |
|---|---|---|
| `UNO_ADDR_EEPROM` 0x57, `UNO_ADDR_DESER` 0x27, `UNO_ADDR_MUX` 0x70 | adapter cards' I2C devices on camera bus 0 | yes, per card |
| `UNO_NUM_GPIO` 8, `UNO_NUM_I2C` 2 | capture board nets | yes |
| `UNO_ADDR_POC` 0x28, `_B` 0x29, `_C` 0x2a | camera power protectors on the GMSL2 cards | yes, per card |
| MAX96724 merged output: port A, two lanes, camera n on virtual channel n | both GMSL2 cards bring out DA0, DA1 and CKA only | register values by `make gmsl-test`; which pins port A's two lanes use is still to be confirmed with ADI |

Hardware changes since these drivers were written, and what they mean for software:

- **Capture board FPGA (27-28 Dec):** the Lattice LFCPNX-100-9CBG256I is replaced by an AMD Artix-7
  XC7A100T-2CSG324I, configured in Master SPI x1 from the W25Q128 (PROGRAM_B, INIT_B and DONE on
  bank 0; CFG_PROGRAMN and CFG_DONE reach the module through the level shifter as before). The
  register map, the 25 MHz clock and every signal the driver uses are unchanged, but the load is
  slower: the Artix-7 clocks its tens of Mbit of configuration in from the flash at a few MHz, so
  `uno_power_on()` waits up to `UNO_CONFIG_TIMEOUT_MS` (20 s) for DONE, and without a DONE line it
  polls the ID register instead of sleeping 300 ms. The TLV75512 the old supply tree had is gone.
- **Compute board bucks (28 Dec):** the LM65645-Q1 converters became three TI TPS54560DDAR with
  PDS560 diodes and Coilcraft XGL6030 inductors. No software interface either way.
- **GMSL2 card:** coax now arrives on four U.FL receptacles; nothing changes for the driver. The MAX20087 power protector sits at 0x28 on camera bus 0 with a 272 mA limit per camera. It powers all outputs by default; `uno_max20087` adds switching, readback and faults (22 Nov).
- **AI accelerator:** the Axelera Metis card on the module's second PCIe port uses Axelera's own driver and Voyager SDK. Nothing here drives it.
- **Wi-Fi and Bluetooth** are a u-blox MAYA-W261 on the module's SDIO and UART pads; it needs NXP's IW611 driver from the BSP.
- **Fan:** 5 V, switched by the PWM of PM8550 GPIO11: `pwm-fan` in `dts/unobox.dtso`.
- **12-camera card:** the driver now creates `uno_max96724` devices at 0x27, 0x2e and 0x4e, and `UNO_NUM_CAMERAS` is 12 (camera = 4 x CSI-2 port + virtual channel). `uno_max96724.c` sets each chip up in the merged, virtual-channel mode this card needs (21 Nov).
- **FPGA logic:** `rtl/uno_core.v` implements this register map and is simulated against it (`make rtl`). `rtl/uno_regs.vh` is generated from `uno_capture.h`, so the two cannot drift apart.
- **Cameras bypass the FPGA (13 Nov):** video arrives on the processor's own camera inputs, so it comes through Qualcomm's camera stack as DMA buffers, not through `uno_capture`. This driver still carries the sensors and the frame-sync records (`UNO_SRC_FRAME`, channel `UNO_FRAME_SYNC`) that give each frame its time. The 4-camera GMSL2 card is wired for the deserializer's merged-output mode too, which is now the driver's default (21 Nov).
- **SPI in place of PCIe (13 Nov):** `uno_capture` is now an SPI driver. It reads the FPGA's record queue in bursts from a threaded interrupt and keeps up to 4096 records for user space; the GPIO chip and the two bit-banged I2C buses work through SPI register accesses, so camera I2C is slow (a few kHz). It binds to a device-tree node like this:

  The device-tree node is in `dts/unobox.dtso`, with the four lines that power the capture board and watch its FPGA configure.

  It compiles clean (`W=1`, sparse) against 5.15 and 7.0 and has never run. The FPGA side of the same protocol is simulated (`make rtl`, 63 checks).

## Running the driver without the hardware

`make cosim` builds `uno_capture.c` for user space, unmodified, against `cosim/shim` and runs it
against the FPGA logic in the simulator: probe, the interrupt, `read()`, every sysfs attribute, GPIO,
I2C probing and unbind, with each SPI transfer going through the FPGA's pins. It is how the driver
and the logic are shown to agree, and it has already found a bug the compiler could not. It is one
thread, so it does not test locking, and it is not a substitute for loading the module on the board.
