#!/bin/sh
#
# Buildroot post-build script: make the image's modules loadable by name.
# The BSP kernel is configured from outside this tree, so depmod is run here
# rather than left to the kernel package, which does not know these modules.

set -e

[ -x "$HOST_DIR/sbin/depmod" ] || {
	echo "post-build: depmod is not in HOST_DIR; the image enables BR2_PACKAGE_KMOD" >&2
	exit 1
}

for rel in "$TARGET_DIR"/lib/modules/*; do
	[ -d "$rel" ] || continue
	"$HOST_DIR"/sbin/depmod -a -b "$TARGET_DIR" "$(basename "$rel")"
done
