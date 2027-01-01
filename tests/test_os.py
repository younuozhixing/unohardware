"""The box's OS tree (src/os/) matches the drivers it loads and the kernel it needs. Nothing here is
built: the checks are structural, and they are what keeps a rename in src/ from leaving the image
with a module that is not loaded, or the fragment without an option a driver cannot do without."""
import os
import re

ROOT = os.path.join(os.path.dirname(__file__), "..")
OS = os.path.join(ROOT, "src", "os")


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


def modules():
    """The modules src/Kbuild builds, by the name modprobe loads them under."""
    text = read(ROOT, "src", "Kbuild")
    return [os.path.splitext(os.path.basename(obj))[0] for obj in re.findall(r"(\S+\.o)\b", text)]


def test_every_module_is_loaded_at_boot_and_uno_capture_first():
    mods = modules()
    assert len(mods) == 5, mods
    script = read(OS, "buildroot", "board", "unobox", "rootfs-overlay", "etc", "init.d", "S99uno")
    loaded = re.findall(r"^\s*modprobe\s+(\S+)", script, re.M)
    assert sorted(loaded) == sorted(mods), (loaded, mods)
    # uno_capture makes the platform and I2C devices the other four bind to
    assert loaded[0] == "uno_capture"
    removed = re.findall(r"^\s*rmmod\s+(\S+)", script, re.M)
    assert removed == list(reversed(loaded))
    # a module that fails to load is named and the script still tries the rest, then exits non-zero
    start = script[script.index("start)"):script.index("stop)")]
    assert start.count("fail=1") == len(mods) and "exit $fail" in start


def test_the_kernel_fragment_carries_what_the_drivers_need():
    text = read(OS, "kernel", "unobox.fragment")
    for option in ("CONFIG_SPI=y", "CONFIG_I2C=y", "CONFIG_I2C_CHARDEV=y", "CONFIG_I2C_ALGOBIT=y",
                   "CONFIG_I2C_HELPER_AUTO=n", "CONFIG_REGMAP_I2C=m",
                   "CONFIG_EEPROM_AT24=m", "CONFIG_I2C_MUX=m", "CONFIG_I2C_MUX_PCA954x=m",
                   "CONFIG_CAN=y", "CONFIG_CAN_DEV=m", "CONFIG_CAN_RAW=m", "CONFIG_TTY=y",
                   "CONFIG_PPS=y", "CONFIG_PPS_GPIO=m", "CONFIG_PWM=y", "CONFIG_PWM_FAN=m",
                   "CONFIG_HWMON=m", "CONFIG_MEDIA_SUPPORT=y", "CONFIG_MEDIA_SUPPORT_FILTER=n",
                   "CONFIG_MEDIA_CONTROLLER=y", "CONFIG_VIDEO_DEV=y", "CONFIG_V4L2_SUBDEV_API=y",
                   "CONFIG_OF_OVERLAY=y", "CONFIG_REGULATOR=y", "CONFIG_TYPEC_FUSB302=m"):
        assert option in text, option
    for line in text.splitlines():
        if line.startswith("CONFIG_"):
            assert "=" in line and not line.endswith("="), line


def test_the_buildroot_tree_is_wired_together():
    tree = os.path.join(OS, "buildroot")
    for rel in ("external.desc", "external.mk", "Config.in", "configs/unobox_defconfig",
                "configs/unobox_qemu_defconfig",
                "package/uno-drivers/Config.in", "package/uno-drivers/uno-drivers.mk",
                "package/uno-middleware/Config.in", "package/uno-middleware/uno-middleware.mk",
                "board/unobox/post-build.sh", "board/unobox/genimage.cfg",
                "board/unobox/qemu-overlay/etc/init.d/S99unotest"):
        assert os.path.exists(os.path.join(tree, rel)), rel
    assert "package/*/*.mk" in read(tree, "external.mk")
    assert "uno-drivers/Config.in" in read(tree, "Config.in")
    assert "uno-middleware/Config.in" in read(tree, "Config.in")
    mk = read(tree, "package", "uno-drivers", "uno-drivers.mk")
    for needed in ("UNO_DRIVERS_SITE", "KDIR", "modules_install", "INSTALL_MOD_PATH",
                   "UNO_DRIVERS_KMAKE", "CROSS_COMPILE"):
        assert needed in mk, needed
    cfg = read(tree, "configs", "unobox_defconfig")
    for line in ("BR2_aarch64=y", "BR2_PACKAGE_UNO_DRIVERS=y", "BR2_ROOTFS_OVERLAY=",
                 "BR2_PACKAGE_UNO_DRIVERS_BSP=y"):
        assert line in cfg, line
    assert "rootfs-overlay" in cfg
    # the validation image: mainline kernel + QEMU, and the boot-time check of the modules
    qemu = read(tree, "configs", "unobox_qemu_defconfig")
    for line in ("BR2_LINUX_KERNEL=y", "BR2_LINUX_KERNEL_CUSTOM_CONFIG_FILE=",
                 "BR2_LINUX_KERNEL_CONFIG_FRAGMENT_FILES=", "BR2_PACKAGE_HOST_QEMU=y",
                 "BR2_PACKAGE_UNO_DRIVERS=y"):
        assert line in qemu, line
    assert "qemu-overlay" in qemu and "qemu-linux.config" in qemu
    assert "kernel/unobox.fragment" in qemu
    # the kernel config the defconfig names is here, and it can load modules
    kconfig = read(tree, "board", "unobox", "qemu-linux.config")
    assert "CONFIG_MODULES=y" in kconfig and "CONFIG_VIRTIO_BLK=y" in kconfig
    # the module build the package calls must offer the two targets it uses
    makefile = read(ROOT, "src", "Makefile")
    assert "modules_install" in makefile and "INSTALL_MOD_PATH" in makefile


def test_the_middleware_package_installs_the_staged_tree():
    mk = read(OS, "buildroot", "package", "uno-middleware", "uno-middleware.mk")
    assert "UNO_MIDDLEWARE_SITE" in mk and "cp -a" in mk and "usr" in mk
    script = read(OS, "unomsg", "build.sh")
    for item in ("cargo build", "libunomsg_capi.so", "unomsg.h", "uno-daemon"):
        assert item in script, item


def test_the_overlay_the_readme_names_exists():
    assert os.path.exists(os.path.join(ROOT, "src", "dts", "unobox.dtso"))
    assert "unobox.dtso" in read(OS, "README.md")


def test_the_build_scripts_pass_the_apt_mirror_through():
    """The build container installs from an apt mirror; the Dockerfile takes it as ARG MIRROR. A
    script that does not pass MIRROR through cannot be built on a network that blocks the default."""
    dockerfile = read(OS, "docker", "Dockerfile")
    assert "ARG MIRROR=" in dockerfile
    for script in (read(OS, "build.sh"), read(OS, "unomsg", "build.sh")):
        assert "--build-arg MIRROR=" in script and "MIRROR=${MIRROR:-http://" in script


def test_the_mainline_header_image_is_pinned():
    """make drivers-mainline compiles the modules against mainline 7.0 headers in the uno-kbuild70
    image. The image is built from two pinned tarballs by tools/images.sh kbuild, which checks both
    sha256s; Ubuntu 24.04's sparse is too old for Linux 7.0's scripts/checker-valid.sh, so the
    Dockerfile builds sparse from the pinned devel snapshot instead."""
    makefile = read(ROOT, "Makefile")
    assert "drivers-mainline:" in makefile and "uno-kbuild70" in makefile
    assert "KDIR=/usr/src/linux-7.0" in makefile and "CHECK=sparse" in makefile
    check = makefile.split("\ncheck:", 1)[1].split("\n", 1)[0]
    assert "drivers-docker" in check and "drivers-mainline" in check
    images = read(ROOT, "tools", "images.sh")
    assert '"$1" = kbuild' in images and "sparse-28d5bf99.tar.gz" in images
    assert "bb7f6d80b387c757b7d14bb93028fcb90f793c5c0d367736ee815a100b3891f0" in images
    assert "98f69f8678c7ca92e0e1c53100da7d3dacb3b1eaa15aa645f65c536764dc196b" in images
    dockerfile = read(ROOT, "tools", "kbuild.Dockerfile")
    assert "linux-7.0.tar.xz" in dockerfile and "sparse-28d5bf99.tar.gz" in dockerfile
    assert "install -m 0755 sparse /usr/local/bin/sparse" in dockerfile
    # the driver README names the kernel the modules were compiled against
    assert "5.15 and 7.0" in read(ROOT, "src", "README.md")


def test_the_image_scripts_are_executable():
    for rel in (("buildroot", "board", "unobox", "post-build.sh"),
                ("buildroot", "board", "unobox", "rootfs-overlay", "etc", "init.d", "S99uno"),
                ("buildroot", "board", "unobox", "qemu-overlay", "etc", "init.d", "S99unotest"),
                ("build.sh",), ("run-qemu.sh",), ("unomsg", "build.sh")):
        assert os.access(os.path.join(OS, *rel), os.X_OK), rel
