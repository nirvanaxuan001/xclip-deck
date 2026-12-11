# Vendored WeType clipboard daemon (`wxclipd`)

xclip-deck does **not** reimplement the WeChat Input Method (微信输入法) protocol.
It ships a prebuilt `wxclipd` binary and talks to it over its control socket.

| Item | Value |
| --- | --- |
| Upstream | https://github.com/YuleBest/wetype-clipboard-sync-linux |
| Pinned commit | `d6160d52900bde407ebc457cec525271c668442d` (2026-10-16) |
| Upstream license | MIT (`wxclipd`), protocol layer `vendor/wx-ime-sdk` Apache-2.0 |
| Protocol SDK | https://github.com/mkdir700/wx-ime-sdk |
| Expected location | `<plugin>/bin/wxclipd` (x86_64 Linux, executable, committed) |
| Runtime state | `$DECKY_PLUGIN_RUNTIME_DIR/wxclipd` (identity key, 0700) |

## Why a binary and not pure Python

The protocol needs protobuf framing, ECDH session keys, WebSocket sub-protocols
and OpenSSL, plus a clipboard selection owner. Reimplementing that in Python
inside a Decky plugin would be a much larger and riskier surface than
supervising the existing MIT daemon.

## How the binary is produced

`bin/wxclipd` **is committed** (x86_64 ELF, ~11 MB, OpenSSL statically linked,
glibc symbol versions ≤ 2.30 so it runs on every SteamOS 3.x). Three ways to
(re)produce it:

- CI artifact: `.github/workflows/wxclipd.yml` (ubuntu-22.04, system OpenSSL) —
  use it to rebuild and refresh the committed file.
- CI build/release (`.github/workflows/build.yaml`, `release.yaml`) does **not**
  rebuild: it verifies `bin/wxclipd` against `bin/wxclipd.sha256` and ships the
  committed binary, so releases stay on the portable glibc 2.31/static-OpenSSL
  build instead of inheriting the runner's glibc 2.39 floor.
- Local Linux: `./tools/build_wxclipd.sh`.
- Local macOS without Docker: `./tools/build_wxclipd_local.sh` — cross-compiles
  with conda's `zig` + `rust-std-x86_64-unknown-linux-gnu`, glibc baseline
  `x86_64-linux-gnu.2.31`, OpenSSL built with `vendored-openssl`.

Local macOS build pins (override via env):

| Component | Version | Source |
| --- | --- | --- |
| zig | 0.17.1 | conda-forge |
| rustc / cargo | 1.100.1 | conda-forge |
| rust-std linux-gnu | 1.100.1 | conda-forge |
| protoc | 29.3 | downloaded from protobuf releases |
| llvm-ar / llvm-ranlib | system LLVM | Homebrew `llvm` |

Everything is installed under `./.dbuild`; the only requirement is `conda` +
Xcode command line tools.

To pin a newer upstream revision, update `WXCLIPD_REF` in
`.github/workflows/wxclipd.yml`, `tools/build_wxclipd.sh` and
`tools/build_wxclipd_local.sh`, then refresh `bin/wxclipd` and the table above.

## Runtime flags used by the plugin

```sh
wxclipd run \
  --state <DECKY_PLUGIN_RUNTIME_DIR>/wxclipd \
  --poll-interval 90 \
  --no-paste-trigger \
  --name "Steam Deck"
```

- `--poll-interval 90` — the required 90 s fallback poll. The server only pushes
  bind/unbind events, never clipboard content, so this poll is what makes
  "phone copied, Deck pasted" work without the paste trigger.
- `--no-paste-trigger` — avoids reading `/dev/input` (no udev rule, no privacy
  cost). The "立即同步 / Sync now" button calls the `sync` control command.
- Clipboard backend is auto-detected (`wl-clipboard` first, then `xclip`); the
  QAM settings tab can force `wayland` or `x11`.
- `bin/xclip` is a small adapter (not upstream): SteamOS has neither
  `wl-clipboard` nor `xclip`, so the adapter forwards to xsel/Klipper/wl-clipboard
  when present and otherwise writes the text to `<runtime>/wetype-inbox.txt`,
  where the plugin picks it up and delivers it through the Steam client
  clipboard (`wetype_text` event). Phone -> Deck works in that mode; Deck -> phone
  still needs a real clipboard tool.

## Updating

1. Bump `WXCLIPD_REF`.
2. Run the `Build wxclipd` workflow.
3. Smoke test on a Deck: bind, sync now, phone → Deck paste, Deck → phone copy.
4. Update this table and `docs/DESIGN-wetype-sync.md` if flags or the control
   protocol changed.

## Attribution

`wxclipd` is © the wetype-clipboard-sync-linux authors, MIT licensed.
`wx-ime-sdk` is © mkdir700 and contributors, Apache-2.0 licensed.
Both are distributed as unmodified upstream sources compiled by CI; this project
only wraps them.
