################################################################################
#
# uno-middleware
#
# unomsg and uno-daemon, built outside Buildroot (src/os/unomsg/build.sh) because
# the middleware needs a newer Rust than Buildroot's own package, and installed
# from the staged tree.
#
################################################################################

UNO_MIDDLEWARE_VERSION = 1.0.0
UNO_MIDDLEWARE_SITE = $(call qstrip,$(BR2_PACKAGE_UNO_MIDDLEWARE_ROOT))
UNO_MIDDLEWARE_SITE_METHOD = local
UNO_MIDDLEWARE_LICENSE = MIT OR Apache-2.0 (unomsg), GPL-2.0-only (uno-daemon)

define UNO_MIDDLEWARE_INSTALL_TARGET_CMDS
	[ -d $(@D)/usr ] || \
		{ echo "uno-middleware: run src/os/unomsg/build.sh and set BR2_PACKAGE_UNO_MIDDLEWARE_ROOT" >&2; exit 1; }
	cp -a $(@D)/usr/. $(TARGET_DIR)/usr/
endef

$(eval $(generic-package))
