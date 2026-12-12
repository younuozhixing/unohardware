################################################################################
#
# uno-drivers
#
# The capture board's out-of-tree modules, built with the repository's own
# src/Makefile against the BSP kernel (BR2_PACKAGE_UNO_DRIVERS_BSP) or against
# Buildroot's own kernel (BR2_LINUX_KERNEL).
#
################################################################################

UNO_DRIVERS_VERSION = 1.0.0
UNO_DRIVERS_SITE = $(BR2_EXTERNAL_UNOBOX_PATH)/../..
UNO_DRIVERS_SITE_METHOD = local
UNO_DRIVERS_LICENSE = GPL-2.0

ifeq ($(BR2_PACKAGE_UNO_DRIVERS_BSP),y)
UNO_DRIVERS_KDIR = $(call qstrip,$(BR2_PACKAGE_UNO_DRIVERS_KDIR))
else
UNO_DRIVERS_DEPENDENCIES = linux
UNO_DRIVERS_KDIR = $(LINUX_DIR)
endif

define UNO_DRIVERS_BUILD_CMDS
	[ -n "$(UNO_DRIVERS_KDIR)" ] || \
		{ echo "uno-drivers: set BR2_PACKAGE_UNO_DRIVERS_KDIR to the BSP kernel build directory" >&2; exit 1; }
	$(MAKE) -C $(@D) KDIR=$(UNO_DRIVERS_KDIR)
endef

define UNO_DRIVERS_INSTALL_TARGET_CMDS
	$(MAKE) -C $(@D) KDIR=$(UNO_DRIVERS_KDIR) INSTALL_MOD_PATH=$(TARGET_DIR) modules_install
endef

$(eval $(generic-package))
