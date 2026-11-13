# Linux drivers

Two out-of-tree kernel modules for the compute board's Linux, plus the register map they share with the FPGA.

**Nothing here has run on hardware.** Both modules compile without warnings (`W=1`, sparse) against Linux 5.15 and 6.8 headers on arm64, and pass the kernel's `checkpatch.pl --strict` except for its advice against version checks, which an out-of-tree module for two kernels needs. The 5.15 build matters because that is the kernel of the Thundercomm C8550 BSP.

| Path | What it is |
|---|---|
| `include/uno_capture.h` | FPGA register map (PCIe BAR0) and the 80-byte event record. The contract between driver and FPGA |
| `kernel/uno_capture.c` | PCIe driver for the capture-board FPGA |
| `kernel/uno_dump.c` | User-space example: prints event records |
| `gmsl/uno_max96724.c` | MAX96724 deserializer on the GMSL2 adapter card |

## Build

```
make -C src KDIR=/path/to/kernel/build
gcc -Isrc/include -o uno_dump src/kernel/uno_dump.c
```

## `uno_capture` (capture board)

- **`/dev/uno_captureN`**: `read()` returns whole `struct uno_event` records (UART bytes, CAN frames, ultrasonic echoes, IMU samples, GPIO edges, camera frame starts), each stamped by the FPGA's nanosecond counter. `write()` sends one UART or CAN record. `poll()` works. One reader at a time.
- **GPIO chip**: GPIO0-7 on J4.
- **Two I2C adapters**: camera I2C bus 0 and 1 on J2. At load the driver looks for an adapter card and creates its devices: identity EEPROM (0x57), then either the deserializer (0x27, GMSL2 card) or the I2C multiplexer (0x70, HDMI card).
- **sysfs** on the PCI device: `sensor_power` (the +5V_SENS switch), `status` (sensor fault, adapter present, PPS lock, dropped records), `time_ns`.
- On load: cameras out of reset, CAN transceivers active, sensor power **off** until `sensor_power` is written. On unload or shutdown: sensors off, CAN in standby, cameras in reset.

## `uno_max96724` (GMSL2 adapter)

Configures the deserializer as the card is wired: four GMSL2 coax links, each forwarded to its own 2-lane CSI-2 port (link n to pipe n to controller n to PHY n). Registers as a V4L2 sub-device; `links_locked` in sysfs shows which cameras have locked. Defaults are four cameras, RAW10, 400 Mbps per lane; the properties `uno,links`, `uno,csi-mbps-per-lane` and `uno,csi-data-type` override them.

## What is missing

1. **The FPGA design.** There is no RTL. `uno_capture.h` defines a register map that the FPGA must implement; until it does, the PCIe driver has nothing to talk to. The PCI device ID `0x554e` is a placeholder.
2. **Video capture.** There is no V4L2 capture driver for the four CSI-2 streams through the FPGA, so the deserializer's sub-device has nothing to bind to yet.
3. **Camera side.** GMSL serializers and image sensors need their own drivers. The MAX96724 driver assumes each serializer sends on its default pipe Z.
4. **HDMI card.** It needs no driver of its own (retimers are strap-configured; Linux's `pca954x` handles the multiplexer), but camera sensor drivers are still needed.
5. **MAX20087 power protector.** It powers all four cameras by default. Linux's `max20086-regulator` driver can add current readback; it is not instantiated here.
6. **CAN as network devices.** CAN frames arrive as records on the character device, not as SocketCAN interfaces.
7. **Deserializer address.** The driver expects 0x27, which the board sets with 10 k from CFG0 to ground (ADI data sheet, Table 7).

## Hardware this code matches (12 Nov)

`make boards` fails if the driver constants disagree with the board data, and `make test` proves that check trips.

| Driver | Board fact | Checked |
|---|---|---|
| `UNO_ADDR_EEPROM` 0x57, `UNO_ADDR_DESER` 0x27, `UNO_ADDR_MUX` 0x70 | adapter cards' I2C devices on camera bus 0 | yes, per card |
| `UNO_NUM_GPIO` 8, `UNO_NUM_I2C` 2 | capture board nets | yes |
| MAX96724 link n to CSI port n, 4 x 2-lane | GMSL2 card pin map | by review against the ADI data sheet |

Hardware changes since these drivers were written, and what they mean for software:

- **GMSL2 card:** coax now arrives on four U.FL receptacles; nothing changes for the driver. The MAX20087 power protector sits at 0x28 on camera bus 0 with a 272 mA limit per camera. It powers all outputs by default, so no driver is needed; `max20086-regulator` would add current readback but needs device-tree data this driver does not create.
- **AI accelerator:** the Axelera Metis card on the module's second PCIe port uses Axelera's own driver and Voyager SDK. Nothing here drives it.
- **Wi-Fi** moves from PCIe to USB; it uses the stock driver of whichever module is chosen.
- **Fan:** 5 V, switched by a module GPIO (PWM). No driver here; use `pwm-fan` in the device tree.
- **12-camera card:** the PCIe driver now creates `uno_max96724` devices at 0x27, 0x2e and 0x4e, and `UNO_NUM_CAMERAS` is 12 (camera = 4 x CSI-2 port + virtual channel). `uno_max96724.c` still sets up four separate 2-lane outputs; the merged, virtual-channel mode this card needs is not written.
- **FPGA logic:** `rtl/uno_core.v` implements this register map and is simulated against it (`make rtl`). `rtl/uno_regs.vh` is generated from `uno_capture.h`, so the two cannot drift apart.
- **Cameras bypass the FPGA (13 Nov):** video arrives on the processor's own camera inputs, so it comes through Qualcomm's camera stack as DMA buffers, not through `uno_capture`. This driver still carries the sensors and the frame-sync records (`UNO_SRC_FRAME`, channel `UNO_FRAME_SYNC`) that give each frame its time. The 4-camera GMSL2 card now also needs the deserializer's merged-output mode, which is not written.
- **SPI in place of PCIe (13 Nov):** `uno_capture` is now an SPI driver. It reads the FPGA's record queue in bursts from a threaded interrupt and keeps up to 4096 records for user space; the GPIO chip and the two bit-banged I2C buses work through SPI register accesses, so camera I2C is slow (a few kHz). It binds to a device-tree node like this:

```
&spiN {
	capture@0 {
		compatible = "uno,capture-fpga";
		reg = <0>;
		spi-max-frequency = <20000000>;
		interrupts-extended = <&tlmm PIN IRQ_TYPE_LEVEL_LOW>;	/* HOST_IRQ_N */
	};
};
```

  It compiles clean (`W=1`, sparse) against 5.15 and 6.8 and has never run. The FPGA side of the same protocol is simulated (`make rtl`, 36 checks).
