#!/bin/sh
# Build the local container images the Makefile needs: uno-route (Freerouting's Java and a virtual
# display, for make route), uno-scad (OpenSCAD, for tools/render_case.sh) and uno-rtl (uno-scad plus
# Icarus Verilog, for make rtl and make cosim). Nothing is pulled but ubuntu:24.04, and the packages
# come from MIRROR, because ports.ubuntu.com is not reachable from every network.
# A build that fails on a download (the mirror drops connections at times) leaves the previous image
# in place: run the script again.
# uno-kbuild22 is Ubuntu 22.04 with gcc and the 5.15 kernel headers, for make cosim and make drivers.
# uno-kbuild70 is Ubuntu 24.04 with the arm64 Linux 7.0 headers built from the release tarball, for
# make drivers-mainline. It is not built by the lines below, because it needs the 150 MB tarball:
#   unoaxel https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.0.tar.xz -o linux-7.0.tar.xz
#   tools/images.sh kbuild linux-7.0.tar.xz
# The 6.8 kernel-build image (uno-kbuild) is not built here.
#
# Freerouting 2.6.0, which tools/route.py can run for a trial (ROUTE_ROUTER=2.6.0, or the ROUTER table),
# is no image: it is the project's native command-line build, one binary, run without Docker or Java.
#   asset:   freerouting-cli-2.6.0-macos-arm64.tar.gz, from the v2.6.0 release (25 Nov 2026) of
#            github.com/freerouting/freerouting
#   sha256:  3ddca95100520dcb8390e88c6b35ea0609a33e58c4c1892cc78f37f7a645ff5e
#   install: tools/images.sh router <the downloaded tar.gz>
#            checks the sum and unpacks to ~/.cache/uno-fr2/cli/freerouting-cli (FREEROUTING_CLI names another place)
# The 2.6.0 jar needs Java 25 and the uno-route image has Java 21, so the jar is not used.
# Freerouting 1.9.0 stays as it was (the jar at ~/.cache/uno/freerouting-1.9.0.jar, run in uno-route):
# it routed all six released boards and they are reproduced with it.
set -e
if [ "$1" = router ]; then
  [ -f "$2" ] || { echo "usage: tools/images.sh router freerouting-cli-2.6.0-macos-arm64.tar.gz"; exit 1; }
  echo "3ddca95100520dcb8390e88c6b35ea0609a33e58c4c1892cc78f37f7a645ff5e  $2" | shasum -a 256 -c -
  mkdir -p "$HOME/.cache/uno-fr2/cli" && tar -xzf "$2" -C "$HOME/.cache/uno-fr2/cli"
  ls -la "$HOME/.cache/uno-fr2/cli/freerouting-cli"
  exit 0
fi
MIRROR=${MIRROR:-http://mirrors.tuna.tsinghua.edu.cn}
if [ "$1" = kbuild ]; then
  [ -f "$2" ] && [ -f "$3" ] || {
    echo "usage: tools/images.sh kbuild linux-7.0.tar.xz sparse-28d5bf99.tar.gz"; exit 1; }
  echo "bb7f6d80b387c757b7d14bb93028fcb90f793c5c0d367736ee815a100b3891f0  $2" | shasum -a 256 -c -
  echo "98f69f8678c7ca92e0e1c53100da7d3dacb3b1eaa15aa645f65c536764dc196b  $3" | shasum -a 256 -c -
  ctx=$(mktemp -d)
  trap 'rm -rf "$ctx"' EXIT
  cp "$2" "$ctx/linux-7.0.tar.xz"
  cp "$3" "$ctx/sparse-28d5bf99.tar.gz"
  cp "$(dirname "$0")/kbuild.Dockerfile" "$ctx/Dockerfile"
  docker build --build-arg MIRROR="$MIRROR" -t uno-kbuild70 "$ctx"
  docker images | grep '^uno-kbuild70'
  exit 0
fi
PRE="sed -i 's#http://ports.ubuntu.com#$MIRROR#; s#http://archive.ubuntu.com#$MIRROR#; s#http://security.ubuntu.com#$MIRROR#' /etc/apt/sources.list.d/ubuntu.sources && apt-get -o Acquire::Retries=5 update && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 install -y --no-install-recommends"
POST="rm -rf /var/lib/apt/lists/*"
printf 'FROM ubuntu:24.04\nRUN %s openjdk-21-jre xvfb xauth libxtst6 libxrender1 libxi6 fontconfig fonts-dejavu-core && %s\n' "$PRE" "$POST" | docker build -t uno-route -
printf 'FROM ubuntu:24.04\nRUN %s openscad xvfb xauth libgl1-mesa-dri fonts-dejavu-core && %s\n' "$PRE" "$POST" | docker build -t uno-scad -
printf 'FROM uno-scad\nRUN apt-get -o Acquire::Retries=5 update && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 install -y --no-install-recommends iverilog && %s\n' "$POST" | docker build -t uno-rtl -
printf 'FROM ubuntu:22.04\nRUN sed -i "s#http://ports.ubuntu.com#%s#; s#http://archive.ubuntu.com#%s#; s#http://security.ubuntu.com#%s#" /etc/apt/sources.list && apt-get -o Acquire::Retries=5 update && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 install -y --no-install-recommends build-essential libc6-dev bc kmod libelf-dev linux-headers-generic && %s\n' "$MIRROR" "$MIRROR" "$MIRROR" "$POST" | docker build -t uno-kbuild22 -
docker images | grep '^uno-'
