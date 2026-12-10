#!/usr/bin/env bash
# Build the vendored wxclipd binary locally on macOS (cross-compile to Linux).
#
# This is an *alternative* to the GitHub Actions workflow. CI (ubuntu) is the
# canonical, reproducible path; this script exists so the binary can be rebuilt
# without Docker when you only have Xcode + conda.
#
# Usage:
#   ./tools/build_wxclipd_local.sh
#
# Requirements:
#   - conda (Anaconda/Miniconda) on PATH
#   - Xcode command line tools (perl, make)
#   - llvm-ar (Homebrew llvm@22 or any llvm install); override with LLVM_AR=...
#   - protoc >= 21; if absent, protoc 29.3 is downloaded from GitHub Releases
#
# Everything is installed under ./.dbuild (git-ignored); nothing outside the
# repository is modified except conda's package cache under ./.conda-pkgs.
#
# Output:
#   bin/wxclipd + bin/wxclipd.sha256

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB="${WXCLIPD_DBUILD:-$ROOT/.dbuild}"
TOOLCHAIN="${WXCLIPD_TOOLCHAIN:-$DB/toolchain}"
CONDA_CACHE="${WXCLIPD_CONDA_CACHE:-$ROOT/.conda-pkgs}"
CARGO_HOME="${WXCLIPD_CARGO_HOME:-$DB/cargo-home}"
PROTOC_DIR="${WXCLIPD_PROTOC_DIR:-$DB/protoc}"
CROSS_TARGET_DIR="${WXCLIPD_TARGET_DIR:-$DB/target}"

WXCLIPD_REF="${WXCLIPD_REF:-d6160d52900bde407ebc457cec525271c668442d}"
WXCLIPD_UPSTREAM="${WXCLIPD_UPSTREAM:-https://github.com/YuleBest/wetype-clipboard-sync-linux.git}"
ZIG_VER="${ZIG_VER:-0.17.1}"
RUST_VER="${RUST_VER:-1.100.1}"
PROTOC_VER="${PROTOC_VER:-29.3}"
# glibc baseline for the produced binary; SteamOS 3.x ships much newer.
GLIBC_TARGET="${GLIBC_TARGET:-x86_64-linux-gnu.2.31}"

log() { printf '\n=== %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# 0. prerequisites
# ---------------------------------------------------------------------------
log "checking prerequisites"
command -v conda >/dev/null || die "conda not found (install Anaconda/Miniconda)"
command -v make >/dev/null || die "make not found (install Xcode command line tools)"
command -v perl >/dev/null || die "perl not found (needed by openssl-src)"

if [ -z "${LLVM_AR:-}" ]; then
  for candidate in \
    /usr/local/opt/llvm@22/bin/llvm-ar \
    /usr/local/opt/llvm/bin/llvm-ar \
    /opt/homebrew/opt/llvm/bin/llvm-ar \
    "$(command -v llvm-ar 2>/dev/null || true)"; do
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then LLVM_AR="$candidate"; break; fi
  done
fi
[ -n "${LLVM_AR:-}" ] && [ -x "$LLVM_AR" ] || die "llvm-ar not found; set LLVM_AR=/path/to/llvm-ar (brew install llvm)"
LLVM_RANLIB="${LLVM_RANLIB:-$(dirname "$LLVM_AR")/llvm-ranlib}"
[ -x "$LLVM_RANLIB" ] || die "llvm-ranlib not found next to $LLVM_AR; set LLVM_RANLIB=..."
log "llvm-ar: $LLVM_AR"
log "llvm-ranlib: $LLVM_RANLIB"

mkdir -p "$DB/home" "$DB/bin" "$CONDA_CACHE" "$CARGO_HOME"
export CONDA_PKGS_DIRS="$CONDA_CACHE"
export HOME="$DB/home"

# ---------------------------------------------------------------------------
# 1. conda toolchain: zig (C cross compiler) + rustc + linux rust-std
# ---------------------------------------------------------------------------
if [ ! -x "$TOOLCHAIN/bin/rustc" ] || [ ! -x "$TOOLCHAIN/bin/zig" ]; then
  log "installing zig $ZIG_VER + rust $RUST_VER + rust-std (linux-gnu) into $TOOLCHAIN"
  conda create -y -q -p "$TOOLCHAIN" -c conda-forge \
    "zig=$ZIG_VER" \
    "rust=$RUST_VER" \
    "rust-std-x86_64-unknown-linux-gnu=$RUST_VER"
fi
ZIG="$TOOLCHAIN/bin/zig"
RUSTC="$TOOLCHAIN/bin/rustc"
CARGO="$TOOLCHAIN/bin/cargo"
[ -x "$ZIG" ] || die "zig missing in $TOOLCHAIN"
[ -x "$RUSTC" ] || die "rustc missing in $TOOLCHAIN"
log "toolchain: $("$ZIG" version) / $("$RUSTC" -vV | sed -n 's/^release: //p')"

# ---------------------------------------------------------------------------
# 2. protoc (conda's protobuf package does not always ship the compiler)
# ---------------------------------------------------------------------------
if [ -z "${PROTOC:-}" ]; then
  if [ -x "$PROTOC_DIR/bin/protoc" ]; then
    PROTOC="$PROTOC_DIR/bin/protoc"
  else
    log "downloading protoc $PROTOC_VER"
    arch="$(uname -m)"
    case "$arch" in
      x86_64) protoc_asset="protoc-$PROTOC_VER-osx-x86_64.zip" ;;
      arm64) protoc_asset="protoc-$PROTOC_VER-osx-aarch_64.zip" ;;
      *) die "unsupported macOS arch: $arch" ;;
    esac
    mkdir -p "$PROTOC_DIR"
    curl -sSfL -o "$DB/protoc.zip" \
      "https://github.com/protocolbuffers/protobuf/releases/download/v$PROTOC_VER/$protoc_asset"
    unzip -o -q "$DB/protoc.zip" -d "$PROTOC_DIR"
    PROTOC="$PROTOC_DIR/bin/protoc"
    chmod +x "$PROTOC"
  fi
fi
export PROTOC
log "protoc: $("$PROTOC" --version)"

# ---------------------------------------------------------------------------
# 3. cross toolchain wrappers
# ---------------------------------------------------------------------------
# `zig cc` is the C compiler/linker for the target. cc-rs and rustc may pass
# Rust triples (--target=x86_64-unknown-linux-gnu) which zig cannot parse, so
# strip them and pin the glibc baseline ourselves.
cat > "$DB/bin/zig-cc-linux" <<EOF
#!/bin/bash
ROOT="$DB"
export ZIG_GLOBAL_CACHE_DIR="\$ROOT/zig-cache"
export ZIG_LOCAL_CACHE_DIR="\$ROOT/zig-local"
args=()
skip=0
for a in "\$@"; do
  if [ "\$skip" = "1" ]; then skip=0; continue; fi
  case "\$a" in
    -target) skip=1 ;;
    -target=*|--target=*) ;;
    *) args[\${#args[@]}]="\$a" ;;
  esac
done
exec "$ZIG" cc -target $GLIBC_TARGET "\${args[@]}"
EOF
chmod +x "$DB/bin/zig-cc-linux"

# zig 0.17's `zig ar` cannot create archives, so use LLVM's archiver in GNU mode.
cat > "$DB/bin/llvm-ar-linux" <<EOF
#!/bin/bash
exec "$LLVM_AR" --format=gnu "\$@"
EOF
chmod +x "$DB/bin/llvm-ar-linux"

# ---------------------------------------------------------------------------
# 4. upstream source at the pinned revision
# ---------------------------------------------------------------------------
SRC="$DB/src/wetype"
if [ ! -d "$SRC/.git" ]; then
  log "cloning $WXCLIPD_UPSTREAM"
  mkdir -p "$(dirname "$SRC")"
  git clone "$WXCLIPD_UPSTREAM" "$SRC"
fi
log "checking out $WXCLIPD_REF"
git -C "$SRC" fetch --all --tags --quiet || true
git -C "$SRC" checkout --quiet "$WXCLIPD_REF"

# The SDK does not expose its `vendored-openssl` feature through wxclipd; add a
# passthrough so OpenSSL is built for the target instead of pkg-config lookup.
if ! grep -q "vendored-openssl" "$SRC/wxclipd/Cargo.toml"; then
  cat >> "$SRC/wxclipd/Cargo.toml" <<'EOF'

[features]
vendored-openssl = ["wx-ime-sdk/vendored-openssl"]
EOF
fi

# ---------------------------------------------------------------------------
# 5. build
# ---------------------------------------------------------------------------
log "building wxclipd for x86_64-unknown-linux-gnu (this takes ~10 min on first run)"
export PATH="$TOOLCHAIN/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export CARGO_HOME
export CARGO_TARGET_DIR="$CROSS_TARGET_DIR"
export CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER="$DB/bin/zig-cc-linux"
export CC_x86_64_unknown_linux_gnu="$DB/bin/zig-cc-linux"
export CXX_x86_64_unknown_linux_gnu="$DB/bin/zig-cc-linux"
export AR_x86_64_unknown_linux_gnu="$DB/bin/llvm-ar-linux"
export RANLIB_x86_64_unknown_linux_gnu="$LLVM_RANLIB"
export ZIG_GLOBAL_CACHE_DIR="$DB/zig-cache"
export ZIG_LOCAL_CACHE_DIR="$DB/zig-local"

"$CARGO" build --release \
  --target x86_64-unknown-linux-gnu \
  --features vendored-openssl \
  --manifest-path "$SRC/wxclipd/Cargo.toml" \
  -j 3

# ---------------------------------------------------------------------------
# 6. install
# ---------------------------------------------------------------------------
BIN="$CROSS_TARGET_DIR/x86_64-unknown-linux-gnu/release/wxclipd"
[ -f "$BIN" ] || die "build finished but $BIN is missing"

mkdir -p "$ROOT/bin"
cp "$BIN" "$ROOT/bin/wxclipd"
chmod 755 "$ROOT/bin/wxclipd"
( cd "$ROOT/bin" && shasum -a 256 wxclipd > wxclipd.sha256 )

log "done"
file "$ROOT/bin/wxclipd" 2>/dev/null || true
ls -lh "$ROOT/bin/wxclipd"
cat "$ROOT/bin/wxclipd.sha256"
