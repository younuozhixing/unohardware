# The mainline kernel-headers image (uno-kbuild70): Ubuntu 24.04 with the tools a kernel build
# needs, and the arm64 Linux 7.0 tree built from the release tarball. It holds what an out-of-tree
# module compiles against — the headers, the host tools and Module.symvers — so `make
# drivers-mainline` can build the modules with W=1 and sparse without host kernel headers.
#
# Ubuntu 24.04's sparse (0.6.4) is too old for Linux 7.0's scripts/checker-valid.sh, which rejects
# __typeof_unqual__; sparse is built from the pinned devel snapshot instead.
#
# Built by `tools/images.sh kbuild linux-7.0.tar.xz sparse-28d5bf99.tar.gz`, which checks both
# tarballs' sha256 and uses them as the build context (the COPYs below).
FROM ubuntu:24.04
ARG MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s#http://ports.ubuntu.com#$MIRROR#; s#http://archive.ubuntu.com#$MIRROR#; s#http://security.ubuntu.com#$MIRROR#" /etc/apt/sources.list.d/ubuntu.sources \
 && apt-get -o Acquire::Retries=5 update \
 && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
      bc bison build-essential ca-certificates cpio flex kmod libelf-dev libssl-dev perl python3 xz-utils \
 && rm -rf /var/lib/apt/lists/*
COPY linux-7.0.tar.xz /tmp/
RUN set -e; mkdir -p /usr/src; tar -xJf /tmp/linux-7.0.tar.xz -C /usr/src; rm /tmp/linux-7.0.tar.xz; \
    cd /usr/src/linux-7.0; \
    make ARCH=arm64 defconfig; \
    make ARCH=arm64 -j"$(nproc)" Image modules; \
    cp Module.symvers /usr/src/Module.symvers.arm64; \
    make ARCH=arm64 clean; \
    make ARCH=arm64 modules_prepare; \
    cp /usr/src/Module.symvers.arm64 Module.symvers; \
    rm /usr/src/Module.symvers.arm64
COPY sparse-28d5bf99.tar.gz /tmp/
RUN set -e; mkdir -p /tmp/sp; tar -xzf /tmp/sparse-28d5bf99.tar.gz -C /tmp/sp; rm /tmp/sparse-28d5bf99.tar.gz; \
    cd /tmp/sp/sparse-28d5bf99a88e136534bd5f38ab87ddd85121feca; \
    make -j"$(nproc)" sparse; \
    install -m 0755 sparse /usr/local/bin/sparse; \
    cd /; rm -rf /tmp/sp
WORKDIR /usr/src/linux-7.0
