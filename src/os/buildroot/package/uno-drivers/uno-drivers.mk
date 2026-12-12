################################################################################
#
# uno-drivers
#
# The capture board's out-of-tree modules, built with the repository's own
# src/Makefile against the BSP kernel (or Buildroot's, when it builds one).
#
################################################################################

UNO_DRIVERS_VERSION = 1.0.0
UNO_DRIVERS_SITE = $(BR2_EXTERNAL_UNOBOX_PATH)/../..
UNO_DRIVERS_SITE_METHOD = local
UNO_DRIVERS_LICENSE = GPL-2.0

UNO_DRIVERS_KDIR = $(call qstrip,$(BR2_PACKAGE_UNO_DRIVERS_KDIR))

ifeq ($(UNO_DRIVERS_KDIR),)
UNO_DRIVERS_DEPENDENCIES = linux
UNO_DRIVERS_KDIR = $(LINUX_DIR)
endif

define UNO_DRIVERS_BUILD_CMDS
	$(MAKE) -C $(@D) KDIR=$(UNO_DRIVERS_KDIR)
endef

define UNO_DRIVERS_INSTALL_TARGET_CMDS
	$(MAKE) -C $(@D) KDIR=$(UNO_DRIVERS_KDIR) INSTALL_MOD_PATH=$(TARGET_DIR) modules_install
endef

$(eval $(generic-package))
