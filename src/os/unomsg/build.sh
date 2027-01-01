#!/bin/sh
# Build the unomsg middleware and uno-daemon for the target, and stage them where the image's
# uno-middleware package picks them up:
#
#   $OUT/usr/lib/libunomsg_capi.so
#   $OUT/usr/include/unomsg.h
#   $OUT/usr/bin/uno-daemon
#
# The build runs in the arm64 build container (src/os/docker/), whose architecture is the target's,
# so cargo compiles natively for the image. UNOMSG_SRC is the middleware checkout (default
# ~/unomsg-rs); the daemon resolves its path dependency as the sibling ../unomsg-rs of this repo.
set -e

repo=$(cd "$(dirname "$0")/../../.." && pwd)
UNOMSG_SRC=${UNOMSG_SRC:-$HOME/unomsg-rs}
OUT=${OUT:-$HOME/uno-os-out/unomsg-root}
# the container's apt mirror, as in src/os/build.sh and tools/images.sh
MIRROR=${MIRROR:-http://mirrors.tuna.tsinghua.edu.cn}

command -v docker >/dev/null 2>&1 || { echo "unomsg: docker is not available" >&2; exit 1; }
[ -f "$UNOMSG_SRC/Cargo.toml" ] || { echo "unomsg: no workspace at $UNOMSG_SRC" >&2; exit 1; }
mkdir -p "$OUT/usr/lib" "$OUT/usr/include" "$OUT/usr/bin"

docker build -q --build-arg MIRROR="$MIRROR" -t uno-buildroot "$repo/src/os/docker"

docker run --rm \
	-v "$repo":/w \
	-v "$UNOMSG_SRC":/unomsg-rs \
	-v "$OUT":/stage \
	-w /w uno-buildroot sh -c '
		set -e
		cargo build --release --manifest-path /unomsg-rs/Cargo.toml -p unomsg-capi
		cargo build --release --manifest-path /w/daemon/Cargo.toml
		install -m 0755 /unomsg-rs/target/release/libunomsg_capi.so /stage/usr/lib/
		install -m 0644 /unomsg-rs/crates/unomsg-capi/include/unomsg.h /stage/usr/include/
		install -m 0755 /w/daemon/target/release/uno-daemon /stage/usr/bin/
		# the C API against the library just staged, run here so a broken ABI fails the build
		gcc -O2 -I/stage/usr/include /w/src/os/unomsg/smoke.c \
		    -L/stage/usr/lib -lunomsg_capi -Wl,-rpath,/usr/lib -o /stage/usr/bin/unomsg-smoke
		LD_LIBRARY_PATH=/stage/usr/lib /stage/usr/bin/unomsg-smoke
	'

for f in usr/lib/libunomsg_capi.so usr/include/unomsg.h usr/bin/uno-daemon usr/bin/unomsg-smoke; do
	[ -s "$OUT/$f" ] || { echo "unomsg: nothing staged at $OUT/$f" >&2; exit 1; }
done
echo "unomsg: staged in $OUT"
