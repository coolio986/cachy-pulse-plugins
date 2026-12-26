#!/bin/sh
# Builds the zensmu that CPU tuning carries: one fixed version, unchanged, and static, so that it needs nothing from the
# system it runs on. Run it in Debian 12: the C library of some systems is compiled for newer processors only.
#   docker run --rm -v "$PWD:/src" -w /src rust:1.96-bookworm cpu-tuning/zensmu/build.sh
set -eu
cd "$(dirname "$0")"
version=0.13.17
commit=c8f35263c10c1c361379120b8f79bc8760ec5a95
sha256=6ac2a97d49d21a321b416b1d30489be08a1a815af03bd5fa00e45015e8cb0f5f
target=x86_64-unknown-linux-gnu
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL -o "$work/source.tar.gz" "https://github.com/brauliobo/zensmu/archive/$commit.tar.gz"
echo "$sha256  $work/source.tar.gz" | sha256sum -c - >/dev/null
tar -xzf "$work/source.tar.gz" -C "$work" --strip-components=1
here=$PWD
cd "$work"
# The version of Rust that is installed, not the one that the source asks to download
export RUSTUP_TOOLCHAIN=${RUSTUP_TOOLCHAIN:-$(rustc --version | cut -d' ' -f2)}
RUSTFLAGS="-C target-feature=+crt-static --remap-path-prefix=$work=zensmu" \
    cargo build --release --locked -p zensmu-cli --target $target
install -m755 "target/$target/release/zensmu" "$here/zensmu"
cp LICENSE "$here/LICENSE"
cd "$here"
strip zensmu
! ldd zensmu 2>/dev/null | grep -q '=>' || { echo "zensmu is not static" >&2; exit 1; }
[ "$(./zensmu --version)" = "zensmu $version" ]
sha256sum zensmu > SHA256SUMS
