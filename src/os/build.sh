#!/bin/sh
# Build the UNO image. Buildroot does not run on macOS, so the build happens in a Linux container
# (src/os/docker/Dockerfile); on an Apple-silicon machine that container is arm64, the architecture
# the image targets.
#
#   src/os/build.sh [defconfig] [make variables...]
#
# For example, with the middleware staged by src/os/unomsg/build.sh (the staging directory is
# mounted at /out in the container):
#
#   src/os/unomsg/build.sh
#   src/os/build.sh unobox_qemu_defconfig BR2_PACKAGE_UNO_MIDDLEWARE=y \
#       BR2_PACKAGE_UNO_MIDDLEWARE_ROOT=/out/unomsg-root
#
# BR_SRC is a Buildroot source tree, OUT the output directory, DL the download cache shared by
# builds. All three default under $HOME.
set -e

here=$(cd "$(dirname "$0")/../.." && pwd)
BR_SRC=${BR_SRC:-$HOME/buildroot-2025.11}
OUT=${OUT:-$HOME/uno-os-out}
DL=${DL:-$HOME/buildroot-dl}
DEFCONFIG=${1:-unobox_defconfig}
[ $# -gt 0 ] && shift
MAKE_ARGS=$*

command -v docker >/dev/null 2>&1 || {
	echo "build: docker is not available; the image is built in a Linux container" >&2
	exit 1
}
[ -f "$BR_SRC/Makefile" ] && [ -d "$BR_SRC/package" ] || {
	echo "build: no Buildroot tree at $BR_SRC; set BR_SRC (see src/os/README.md)" >&2
	exit 1
}
mkdir -p "$OUT" "$DL"

docker build -q -t uno-buildroot "$here/src/os/docker"

docker run --rm \
	-v "$here":/w \
	-v "$BR_SRC":/br \
	-v "$OUT":/out \
	-v "$DL":/dl \
	-w /w uno-buildroot sh -c "
		set -e
		make -C /br O=/out BR2_EXTERNAL=/w/src/os/buildroot BR2_DL_DIR=/dl $DEFCONFIG $MAKE_ARGS
		make -C /br O=/out BR2_DL_DIR=/dl $MAKE_ARGS -j\$(nproc)
	"
