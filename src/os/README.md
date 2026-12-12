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

Buildroot itself is not vendored (it is a separate project). Fetch it once, then build out of tree:

```sh
git clone https://github.com/buildroot/buildroot ../buildroot    # or your mirror
make -C ../buildroot BR2_EXTERNAL=$PWD/src/os/buildroot O=$PWD/out/os unobox_defconfig
```

Point the modules at the BSP kernel build (the directory that has `Module.symvers` and `include/`):

```sh
make -C ../buildroot BR2_EXTERNAL=$PWD/src/os/buildroot O=$PWD/out/os \
     BR2_PACKAGE_UNO_DRIVERS_KDIR=/path/to/c8550-kernel menuconfig   # then save
make -C ../buildroot BR2_EXTERNAL=$PWD/src/os/buildroot O=$PWD/out/os -j$(sysctl -n hw.ncpu)
```

With no `BR2_PACKAGE_UNO_DRIVERS_KDIR`, the package builds against Buildroot's own kernel, for a
mainline-kernel board. The output is `out/os/images/rootfs.ext4` (and `rootfs.tar`). Put it on the
module's eMMC or an SD card, apply `src/dts/unobox.dtso` in the BSP's boot configuration, and boot
the BSP kernel.

The image does not include a bootloader or a kernel: IMDT's BSP owns those, and its kernel version
must be the one the modules were built against. `make drivers-docker` compiles the same modules
against 5.15, the BSP's line.

## Module load order

`S99uno` loads `uno_capture` first: it brings up the FPGA, the GPIO chip and the three I2C adapters.
`uno_can` and `uno_tty` bind to the platform devices it creates, and the two GMSL drivers bind to the
deserializer and power-protector devices `uno_capture` creates on the camera bus. Unloading runs in
the reverse order. Every module is also loadable by hand (`modprobe uno_capture`, and so on) on a
running system.

## Checking the tree

`tests/test_os.py` checks this tree without building it: every module in `src/Kbuild` is loaded by
`S99uno` in an order that puts `uno_capture` first, the kernel fragment carries the options those
drivers need, and the defconfig selects the external package and the overlay. `make test` runs it.
