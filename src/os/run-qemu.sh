#!/bin/sh
# Boot the QEMU validation image in the build container and read the guest's own verdict.
#
#   src/os/run-qemu.sh [timeout-seconds]
#
# The guest's S99unotest checks the five modules (load, unload, reload), the daemon's topic table
# and the C API smoke test, prints PASS or FAIL and powers off. This script fails unless the PASS
# line is there and no FAIL line is, so a broken image is a non-zero exit, not just a log to read.
#
# The image and QEMU come from the build volume; run src/os/build.sh unobox_qemu_defconfig first.
set -e

OUT_VOL=${OUT_VOL:-uno-os-out}
WAIT=${1:-600}
log=$(mktemp)
trap 'rm -f "$log"' EXIT

set -- docker run --rm -v "$OUT_VOL":/out uno-buildroot \
	timeout "$WAIT" /out/host/bin/qemu-system-aarch64 -M virt -cpu cortex-a53 -smp 2 -m 512 -nographic \
	-kernel /out/images/Image -append "console=ttyAMA0 root=/dev/vda rw" \
	-drive file=/out/images/rootfs.ext4,format=raw,if=virtio

"$@" | tee "$log" || true

if grep -q "^FAIL" "$log"; then
	echo "qemu: the guest reported a failure" >&2
	exit 1
fi
if ! grep -q "PASS: all five modules" "$log"; then
	echo "qemu: no PASS line from the guest (see above)" >&2
	exit 1
fi
echo "qemu: the image passed its boot checks"
