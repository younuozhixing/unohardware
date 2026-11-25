#!/bin/sh
# Build the local container images the Makefile needs: uno-route (Freerouting's Java and a virtual
# display, for make route), uno-scad (OpenSCAD, for tools/render_case.sh) and uno-rtl (uno-scad plus
# Icarus Verilog, for make rtl and make cosim). Nothing is pulled but ubuntu:24.04, and the packages
# come from MIRROR, because ports.ubuntu.com is not reachable from every network.
# uno-kbuild22 is Ubuntu 22.04 with gcc and the 5.15 kernel headers, for make cosim and make drivers.
# The 6.8 kernel-build image (uno-kbuild) is not built here.
set -e
MIRROR=${MIRROR:-http://mirrors.tuna.tsinghua.edu.cn}
PRE="sed -i 's#http://ports.ubuntu.com#$MIRROR#; s#http://archive.ubuntu.com#$MIRROR#; s#http://security.ubuntu.com#$MIRROR#' /etc/apt/sources.list.d/ubuntu.sources && apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends"
POST="rm -rf /var/lib/apt/lists/*"
printf 'FROM ubuntu:24.04\nRUN %s openjdk-21-jre xvfb xauth libxtst6 libxrender1 libxi6 fontconfig fonts-dejavu-core && %s\n' "$PRE" "$POST" | docker build -t uno-route -
printf 'FROM ubuntu:24.04\nRUN %s openscad xvfb xauth libgl1-mesa-dri fonts-dejavu-core && %s\n' "$PRE" "$POST" | docker build -t uno-scad -
printf 'FROM uno-scad\nRUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends iverilog && %s\n' "$POST" | docker build -t uno-rtl -
printf 'FROM ubuntu:22.04\nRUN sed -i "s#http://ports.ubuntu.com#%s#; s#http://archive.ubuntu.com#%s#; s#http://security.ubuntu.com#%s#" /etc/apt/sources.list && apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends build-essential libc6-dev bc kmod libelf-dev linux-headers-generic && %s\n' "$MIRROR" "$MIRROR" "$MIRROR" "$POST" | docker build -t uno-kbuild22 -
docker images | grep '^uno-'
