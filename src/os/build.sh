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
# The output and download trees live in Docker volumes, not in directories on this machine: macOS'
# filesystem is case-insensitive and the kernel source has paths that differ only in case, which tar
# cannot extract there. The finished images are copied to EXTRACT afterwards.
#
# BR_SRC is a Buildroot source tree; EXTRACT is where the images are copied; OUT_VOL, DL_VOL name
# the build and download volumes; SEED_DL is a directory whose download cache is copied in once.
set -e

here=$(cd "$(dirname "$0")/../.." && pwd)
BR_SRC=${BR_SRC:-$HOME/buildroot-2025.11}
EXTRACT=${EXTRACT:-$HOME/uno-os-out}
OUT_VOL=${OUT_VOL:-uno-os-out}
DL_VOL=${DL_VOL:-uno-os-dl}
SEED_DL=${SEED_DL:-$HOME/buildroot-dl}
DEFCONFIG=${1:-unobox_defconfig}
[ $# -gt 0 ] && shift
MAKE_ARGS=$*
# The container's apt mirror; the same variable tools/images.sh uses. Set MIRROR to a mirror your
# network can reach when the default one is blocked.
MIRROR=${MIRROR:-http://mirrors.tuna.tsinghua.edu.cn}

command -v docker >/dev/null 2>&1 || {
	echo "build: docker is not available; the image is built in a Linux container" >&2
	exit 1
}
[ -f "$BR_SRC/Makefile" ] && [ -d "$BR_SRC/package" ] || {
	echo "build: no Buildroot tree at $BR_SRC; set BR_SRC (see src/os/README.md)" >&2
	exit 1
}
mkdir -p "$EXTRACT"

docker build -q --build-arg MIRROR="$MIRROR" -t uno-buildroot "$here/src/os/docker"
docker volume create "$OUT_VOL" >/dev/null
docker volume create "$DL_VOL" >/dev/null

# The host cache makes the first run much shorter; copied once, then kept in the volume.
if [ -d "$SEED_DL" ]; then
	docker run --rm -v "$DL_VOL":/dl -v "$SEED_DL":/seed:ro uno-buildroot sh -c \
		'[ -e /dl/.seeded ] || { cp -an /seed/. /dl/; touch /dl/.seeded; }'
fi

set -- docker run --rm \
	-v "$here":/w \
	-v "$BR_SRC":/br \
	-v "$OUT_VOL":/out \
	-v "$DL_VOL":/dl \
	-w /w
# A BSP kernel tree is mounted read-only at /bsp; name it with KDIR_MOUNT and set
# BR2_PACKAGE_UNO_DRIVERS_KDIR=/bsp.
[ -n "${KDIR_MOUNT:-}" ] && set -- "$@" -v "$KDIR_MOUNT":/bsp:ro
# The middleware staging tree is mounted read-only at /stage when it exists; set
# BR2_PACKAGE_UNO_MIDDLEWARE_ROOT=/stage. UNOMSG_STAGE names another directory.
STAGE=${UNOMSG_STAGE:-$HOME/uno-os-out/unomsg-root}
[ -d "$STAGE" ] && set -- "$@" -v "$STAGE":/stage:ro
set -- "$@" uno-buildroot sh -c "
		set -e
		make -C /br O=/out BR2_EXTERNAL=/w/src/os/buildroot BR2_DL_DIR=/dl $DEFCONFIG $MAKE_ARGS
		make -C /br O=/out BR2_DL_DIR=/dl $MAKE_ARGS -j\$(nproc)
	"
"$@"

# The images, on this machine, for flashing or for an emulator started outside the container.
docker run --rm -v "$OUT_VOL":/out -v "$EXTRACT":/x uno-buildroot sh -c \
	'rm -rf /x/images && cp -a /out/images /x/'
echo "build: images in $EXTRACT/images"
