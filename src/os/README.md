# The box's operating system

A minimal Linux userland for the UNO stack, built with Buildroot from this repository's own external
tree, plus the capture board's out-of-tree kernel modules. Nothing here has run on hardware.

## Why Buildroot

The compute module (IMDT IM-SOM-8553, Qualcomm C8550) comes with a vendor BSP: bootloader, kernel
5.15 and a large userland. The box needs a few hundred kilobytes of tools, the modules in
`src/kernel/` and `src/gmsl/`, and a way to load them at boot. Buildroot gives that in one small,
reproducible image (busybox, no systemd, no package manager, 20 MB class) and cross-compiles
everything on any Linux host. Yocto would work but brings a much larger build system for the same
result; a Debian or Ubuntu rootfs is tens of times larger and drags in a package manager the box
does not need. Buildroot is also the only one of the three whose whole configuration is a handful of
text files in this repository.

The kernel itself is the BSP's, not ours: the C8550's drivers (display, camera, PCIe, Wi-Fi) are
NXP's and Qualcomm's and are not in this repository. This tree builds the userland and the modules
against that kernel; `kernel/unobox.fragment` lists the kernel options the box's own peripherals
need, for the day the kernel is rebuilt from the BSP tree.

## What is in the image

| Piece | From |
|---|---|
| busybox, kmod (`modprobe`, `depmod`) | Buildroot |
| `ip`, `candump`/`cansend` (iproute2, can-utils) | Buildroot |
| `i2cdetect`/`i2cget` (i2c-tools), `gpioinfo`/`gpioset` (libgpiod) | Buildroot |
| `v4l2-ctl` (v4l-utils), `sensors` (lm-sensors) | Buildroot |
| `uno_capture`, `uno_can`, `uno_tty`, `uno_max96724`, `uno_max20087` | `src/`, through the `uno-drivers` package |
| `S99uno` init script: loads the modules in dependency order | `board/unobox/rootfs-overlay/` |
| `unobox.dtso` device-tree overlay | `src/dts/`, applied by the BSP's bootloader |

The camera sensors, the Wi-Fi/Bluetooth module (NXP IW611) and the Axelera accelerator need their
vendors' drivers and user space; they are installed on top of this image from the BSP, not built
here.

## Build

Buildroot itself is not vendored. Fetch a source tree (the scripts look in `~/buildroot-2025.11`
unless `BR_SRC` says otherwise), then:

```sh
src/os/build.sh unobox_defconfig
```

`src/os/build.sh` runs Buildroot in a Linux container (`docker/Dockerfile`), because Buildroot does
not support macOS, and keeps the output and download trees in Docker volumes: macOS' filesystem is
case-insensitive and the kernel source has paths that differ only in case, which tar cannot extract
onto it. The finished images are copied to `~/uno-os-out/images/` (`EXTRACT` overrides that).
The container installs its build tools from an apt mirror; set `MIRROR=http://mirrors.aliyun.com`
(or another mirror your network reaches) when the default one is blocked.

For the BSP kernel, mount its build directory (the one with `Module.symvers` and `include/`) and
point the package at it:

```sh
src/os/build.sh unobox_defconfig KDIR_MOUNT=/path/to/c8550-kernel \
    BR2_PACKAGE_UNO_DRIVERS_KDIR=/bsp
```

With no `BR2_PACKAGE_UNO_DRIVERS_KDIR` and no BSP option, the modules build against Buildroot's own
kernel, for a mainline-kernel board. Put `images/rootfs.ext4` on the module's eMMC or an SD card,
apply `src/dts/unobox.dtso` in the BSP's boot configuration, and boot the BSP kernel.

The image does not include a bootloader or a kernel: IMDT's BSP owns those, and its kernel version
must be the one the modules were built against. `make drivers-docker` compiles the same modules
against 5.15, the BSP's line; `make drivers-mainline` compiles them against mainline 7.0 headers,
the kernel the validation image uses.

## Module load order

`S99uno` loads `uno_capture` first: it brings up the FPGA, the GPIO chip and the three I2C adapters.
`uno_can` and `uno_tty` bind to the platform devices it creates, and the two GMSL drivers bind to the
deserializer and power-protector devices `uno_capture` creates on the camera bus. Unloading runs in
the reverse order. Every module is also loadable by hand (`modprobe uno_capture`, and so on) on a
running system.

## Validating the image under QEMU

`unobox_qemu_defconfig` builds the same userland with a mainline arm64 kernel and QEMU instead of the
BSP, so the five modules can be loaded and unloaded on a running image without the hardware. The
image's `S99unotest` (only in that configuration) checks that all five are loaded after `S99uno`,
unloads and reloads them in dependency order, fails on a kernel oops and powers the machine off.

```
src/os/build.sh unobox_qemu_defconfig
src/os/run-qemu.sh
```

`run-qemu.sh` boots the image in the build container, tees the console and exits non-zero unless the
guest printed its PASS line and no FAIL line.

The console ends with `PASS: all five modules load, unload and reload` or a `FAIL:` line. That
proves the modules, their dependencies and the init order on the image; it cannot prove a probe
against the FPGA or the camera chips, which the QEMU machine does not have — `make cosim` and
`make gmsl-test` do that on the host.

## The middleware

The unomsg middleware (`~/unomsg-rs`) and `daemon/` are built for the image by
`src/os/unomsg/build.sh`, in the same arm64 container. It stages `libunomsg_capi.so`, `unomsg.h` and
`uno-daemon`; the `uno-middleware` package installs that staging tree when
`BR2_PACKAGE_UNO_MIDDLEWARE_ROOT` names it. Buildroot's own Rust is older than the middleware's
minimum, which is why this step runs outside Buildroot.

## Checking the tree

`tests/test_os.py` checks this tree without building it: every module in `src/Kbuild` is loaded by
`S99uno` in an order that puts `uno_capture` first, the kernel fragment carries the options those
drivers need, and the defconfig selects the external package and the overlay. `make test` runs it.
