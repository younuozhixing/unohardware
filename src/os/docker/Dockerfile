# Build environment for the UNO image. Buildroot does not support macOS as a host, so it runs in a
# Linux container; on an Apple-silicon machine the container is arm64, the same architecture the
# image targets, so nothing is emulated.
#
# Rust is here for the middleware (unomsg-rs, uno-daemon), whose workspace needs a newer toolchain
# than Buildroot's own Rust package. The container's architecture is the target's, so cargo builds
# arm64 binaries directly.
FROM ubuntu:24.04

ARG MIRROR=http://mirrors.tuna.tsinghua.edu.cn
ARG RUST_VERSION=1.90.0

RUN sed -i "s#http://ports.ubuntu.com#$MIRROR#; s#http://archive.ubuntu.com#$MIRROR#; s#http://security.ubuntu.com#$MIRROR#" /etc/apt/sources.list.d/ubuntu.sources \
 && apt-get -o Acquire::Retries=5 update \
 && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
      bc binutils bzip2 ca-certificates capnproto cpio curl file g++ gcc gawk git gzip \
      libncurses-dev make patch perl python3 rsync sed tar unzip wget which \
 && rm -rf /var/lib/apt/lists/*

RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs \
      | sh -s -- -y --profile minimal --default-toolchain ${RUST_VERSION}
ENV PATH=/root/.cargo/bin:$PATH
