#!/bin/sh
# Build the camera-card drivers for user space, unmodified, and check what each does to its chip:
# the deserializer's register set-up and the power protector's readings, switching and fault
# reporting. Usage: cosim/gmsl/run.sh   (any C compiler; CC overrides). Exits non-zero if either fails.
set -e
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$here/../build"
for t in max96724:test.c max20087:test_max20087.c; do
    name=${t%%:*}
    ${CC:-cc} -O1 -Wall -Wno-unused-function -Wno-unused-variable -I"$here" -I"$here/../../src/include" \
        -o "$here/../build/${name}_test" "$here/${t##*:}"
    rc=0
    out=$("$here/../build/${name}_test") || rc=$?       # the driver's own log lines are dropped below
    printf '%s\n' "$out" | grep "^PASS\|^FAIL" | sed "s/^/uno_$name  /"
    [ "$rc" = 0 ] || exit "$rc"
done
echo "PASS: both camera-card drivers"
