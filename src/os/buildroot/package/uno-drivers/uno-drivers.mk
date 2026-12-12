################################################################################
#
# uno-drivers
#
# The capture board's out-of-tree modules. Against Buildroot's own kernel they
# are built through kbuild with the kernel's cross compiler and flags; against a
# BSP kernel (BR2_PACKAGE_UNO_DRIVERS_BSP) the repository's src/Makefile is used
# with the BSP kernel's build directory.
#
################################################################################

UNO_DRIVERS_VERSION = 1.0.0
UNO_DRIVERS_SITE = $(BR2_EXTERNAL_UNOBOX_PATH)/../..
UNO_DRIVERS_SITE_METHOD = local
UNO_DRIVERS_LICENSE = GPL-2.0

ifeq ($(BR2_PACKAGE_UNO_DRIVERS_BSP),y)

UNO_DRIVERS_KDIR = $(call qstrip,$(BR2_PACKAGE_UNO_DRIVERS_KDIR))
UNO_DRIVERS_ARCH = $(call qstrip,$(BR2_PACKAGE_UNO_DRIVERS_ARCH))
UNO_DRIVERS_CROSS = $(call qstrip,$(BR2_PACKAGE_UNO_DRIVERS_CROSS_COMPILE))
# src/Makefile forwards these to kbuild; a BSP kernel for another architecture needs both.
UNO_DRIVERS_KMAKE = $(if $(UNO_DRIVERS_ARCH),ARCH=$(UNO_DRIVERS_ARCH)) \
	$(if $(UNO_DRIVERS_CROSS),CROSS_COMPILE=$(UNO_DRIVERS_CROSS))

define UNO_DRIVERS_BUILD_CMDS
	[ -n "$(UNO_DRIVERS_KDIR)" ] || \
		{ echo "uno-drivers: set BR2_PACKAGE_UNO_DRIVERS_KDIR to the BSP kernel build directory" >&2; exit 1; }
	$(MAKE) -C $(@D) KDIR=$(UNO_DRIVERS_KDIR) $(UNO_DRIVERS_KMAKE)
endef

define UNO_DRIVERS_INSTALL_TARGET_CMDS
	$(MAKE) -C $(@D) KDIR=$(UNO_DRIVERS_KDIR) INSTALL_MOD_PATH=$(TARGET_DIR) $(UNO_DRIVERS_KMAKE) modules_install
endef

else

# Buildroot's own kernel: kbuild must run with its ARCH and cross compiler, not
# the container's host gcc.
UNO_DRIVERS_DEPENDENCIES = linux

define UNO_DRIVERS_BUILD_CMDS
	$(MAKE) $(LINUX_MAKE_FLAGS) -C $(LINUX_DIR) M=$(@D) modules
endef

define UNO_DRIVERS_INSTALL_TARGET_CMDS
	$(MAKE) $(LINUX_MAKE_FLAGS) -C $(LINUX_DIR) M=$(@D) INSTALL_MOD_PATH=$(TARGET_DIR) modules_install
endef

endif

$(eval $(generic-package))
