#!/usr/bin/env bash
# Build the vendored wxclipd binary for the plugin.
#
# Usage (Linux; on macOS use the GitHub Actions workflow instead):
#   ./tools/build_wxclipd.sh
#
# Outputs:
#   bin/wxclipd         x86_64 Linux binary (755)
#   bin/wxclipd.sha256  checksum
#
# Requires: git, cargo/rustc (stable), protobuf-compiler, libssl-dev, pkg-config,
#           and the usual C toolchain.

set -euo pipefail

WXCLIPD_REF="${WXCLIPD_REF:-d6160d52900bde407ebc457cec525271c668442d}"
UPSTREAM="${WXCLIPD_UPSTREAM:-https://github.com/YuleBest/wetype-clipboard-sync-linux.git}"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
WORK_DIR="${WXCLIPD_WORKDIR:-$(mktemp -d)}"
OUT_DIR="${PLUGIN_ROOT}/bin"

command -v cargo >/dev/null || { echo "cargo not found" >&2; exit 1; }
command -v protoc >/dev/null || { echo "protoc not found (install protobuf-compiler)" >&2; exit 1; }

echo "==> Fetching ${UPSTREAM} @ ${WXCLIPD_REF}"
if [ ! -d "${WORK_DIR}/wetype" ]; then
  git clone "${UPSTREAM}" "${WORK_DIR}/wetype"
fi
git -C "${WORK_DIR}/wetype" fetch --all --tags --quiet || true
git -C "${WORK_DIR}/wetype" checkout "${WXCLIPD_REF}"

echo "==> Building wxclipd (release)"
cargo build --release --manifest-path "${WORK_DIR}/wetype/wxclipd/Cargo.toml" -j 3

mkdir -p "${OUT_DIR}"
cp "${WORK_DIR}/wetype/wxclipd/target/release/wxclipd" "${OUT_DIR}/wxclipd"
strip "${OUT_DIR}/wxclipd" 2>/dev/null || true
chmod 755 "${OUT_DIR}/wxclipd"
( cd "${OUT_DIR}" && sha256sum wxclipd > wxclipd.sha256 )

echo "==> Done"
ls -l "${OUT_DIR}/wxclipd"
cat "${OUT_DIR}/wxclipd.sha256"
file "${OUT_DIR}/wxclipd" 2>/dev/null || true
