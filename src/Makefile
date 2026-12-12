# Out-of-tree build:  make KDIR=/path/to/kernel/build [ARCH=arm64] [CROSS_COMPILE=aarch64-linux-gnu-]
KDIR ?= /lib/modules/$(shell uname -r)/build
ARCH ?=
CROSS_COMPILE ?=
# kbuild needs the kernel's architecture and compiler when it is not the host's.
KBUILD_ARGS = $(if $(ARCH),ARCH=$(ARCH)) $(if $(CROSS_COMPILE),CROSS_COMPILE=$(CROSS_COMPILE))

all:
	$(MAKE) -C $(KDIR) M=$(CURDIR) $(KBUILD_ARGS) modules

# Used by the Buildroot package (src/os/): install into an image's root, not the host's /lib/modules.
modules_install:
	$(MAKE) -C $(KDIR) M=$(CURDIR) $(KBUILD_ARGS) INSTALL_MOD_PATH=$(INSTALL_MOD_PATH) modules_install

help:
	@echo "make KDIR=/path/to/kernel/build                build the five modules"
	@echo "make KDIR=... modules_install INSTALL_MOD_PATH=...  install them into an image"
	@echo "add ARCH=arm64 CROSS_COMPILE=... when the kernel is not the host's"

# `make` needs the kernel tree; `make clean` does not, because it removes the artefacts by name.
# A machine with no kernel headers (a laptop, a fresh checkout) must still be able to clean.
clean:
	rm -f *.o *.ko *.mod *.mod.c *.mod.o *.a .*.cmd modules.order Module.symvers
	rm -rf .tmp_versions
	rm -f kernel/*.o kernel/*.ko kernel/*.mod kernel/*.mod.c kernel/*.mod.o kernel/*.a
	rm -f kernel/.*.cmd kernel/modules.order kernel/Module.symvers
	rm -rf kernel/.tmp_versions
	rm -f gmsl/*.o gmsl/*.ko gmsl/*.mod gmsl/*.mod.c gmsl/*.mod.o gmsl/*.a
	rm -f gmsl/.*.cmd gmsl/modules.order gmsl/Module.symvers
	rm -rf gmsl/.tmp_versions
