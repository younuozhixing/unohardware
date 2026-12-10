# Out-of-tree build:  make KDIR=/path/to/kernel/build
KDIR ?= /lib/modules/$(shell uname -r)/build

all:
	$(MAKE) -C $(KDIR) M=$(CURDIR) modules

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
