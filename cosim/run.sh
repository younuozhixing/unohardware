#!/bin/sh
# Build the driver for user space (in the kernel-build image, which has gcc) and run it against the
# FPGA logic (in the simulator image). Usage: cosim/run.sh [records.bin]
set -e
root=$(cd "$(dirname "$0")/.." && pwd)
out=${1:-}
mkdir -p "$root/cosim/build"
docker run --rm -v "$root":/w -w /w uno-kbuild22 gcc -static -O1 -Wall -Wno-unused-function \
    -Icosim/shim -Isrc/include -o cosim/build/harness cosim/harness.c src/kernel/uno_capture.c src/kernel/uno_can.c src/kernel/uno_tty.c
docker run --rm -v "$root":/w -w /w uno-rtl sh -c '
    iverilog -g2012 -o /tmp/cosim.vvp cosim/uno_cosim_tb.v rtl/uno_top.v rtl/uno_spi.v rtl/uno_core.v \
        rtl/uno_uart_rx.v rtl/uno_uart_tx.v rtl/uno_can_rx.v rtl/uno_can_tx.v rtl/uno_sensor_spi.v -I rtl &&
    rm -f /tmp/cosim.cmd /tmp/cosim.rsp && mkfifo /tmp/cosim.cmd /tmp/cosim.rsp &&
    (vvp -n /tmp/cosim.vvp > /tmp/vvp.log 2>&1 &) &&
    timeout 900 cosim/build/harness '"${out:+cosim/build/$out}"' ; rc=$?; grep -v "^$" /tmp/vvp.log | tail -3; exit $rc'
