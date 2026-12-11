# XClip Deck - Steam Deck file transfer + WeType clipboard sync

[Chinese](README.md) | [English](README-English.md)

XClip Deck is a Decky Loader plugin: move files to your Steam Deck from a phone browser, manage them
without leaving Game Mode, and bridge the WeChat Input Method (WeType) cross-device clipboard into the
Deck. It is a fork of [Friendeck](https://github.com/panyiwei-home/Friendeck) that keeps the original
file-transfer features, rewrites the HTTP service lifecycle, and adds a WeType clipboard channel.

![License](https://img.shields.io/badge/license-GPL--3.0-blue.svg)
![Platform](https://img.shields.io/badge/platform-Steam%20Deck-orange.svg)

## Table of Contents

- [Fork origin](#fork-origin)
- [Screenshots](#screenshots)
- [Core features](#core-features)
- [WeType clipboard sync](#wetype-clipboard-sync)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Quick start](#quick-start)
- [Settings](#settings)
- [Known limitations](#known-limitations)
- [Troubleshooting](#troubleshooting)
- [Development](#development)
- [License](#license)
- [Credits](#credits)

## Fork origin

This project is a fork of **Friendeck** (originally named **Decky-send**, by Panyiwei):

- Upstream: <https://github.com/panyiwei-home/Friendeck>
- This fork: <https://github.com/nirvanaxuan001/xclip-deck>
- License: GPL-3.0, inherited from upstream

What this fork changes:

| Change | Details |
| --- | --- |
| **Self-healing service** | Rewritten start/stop/watchdog: correct listening-socket ownership, HTTP health checks via `GET /api/health`, automatic recovery from a wedged server — no more "restart the Deck" |
| **WeType clipboard** | New WeType cross-device paste channel: bundled `wxclipd`, 6-digit pairing, 90 s fallback polling, one-tap **Sync now** |
| **Web pairing UI** | `/wetype.html` page plus a floating entry point in the remote web UI |
| **Identity isolation** | Renamed to XClip Deck; logs, data directory and notifications are separate, so it can coexist with upstream without conflicts |
| **Binary distribution** | The plugin ships an x86_64 Linux `wxclipd`; nothing to compile or install on the Deck |

> The WeType channel relies on a community reverse-engineered protocol (see `wetype/VENDOR.md`); it is
> not affiliated with Tencent/WeChat and may break when the official app changes.

## Screenshots

<img width="70%" height="70%" alt="XClip Deck UI" src="https://github.com/user-attachments/assets/8ba29128-50e4-4217-8e8a-81410c7758de" />

> The screenshot shows the upstream UI. The new WeType panel and `/wetype.html` pairing page are not
> captured yet.

## Core features

- **WeType clipboard sync** - Copy on the phone, paste on the Deck (and the other way round). 90 s fallback polling plus an on-demand **Sync now**; bind with a 6-digit code from the QAM panel or from the phone's browser, list/unbind paired devices.
- **Self-healing server, no Deck restart** - A wedged HTTP service (port bound, no responses) is detected and recycled by a bounded watchdog. If another process owns the port, the panel reports it instead of pretending success.
- **LAN wireless transfer** - Drag-and-drop uploads from a phone or PC browser, chunked transfer with integrity checks.
- **Web file manager** - Browse, copy/paste, download locally, add to Steam library, rename, extract, pin; no desktop mode required.
- **Media management** - Browse Deck screenshots and videos, multi-select and batch download.
- **Text clipboard** - Send long text from the browser to the Deck clipboard (handy with a controller).
- **Scan to connect, no client** - The plugin shows a QR code and URL; the receiver only needs a modern browser.
- **Web terminal** (upstream feature) - Run commands and read output from the browser for quick diagnostics.

## WeType clipboard sync

> Uses the bundled `wxclipd` binary (open-source Linux implementation of the WeType cross-device paste protocol, see `wetype/VENDOR.md`).

1. In the QAM panel open **WeType -> Enable clipboard sync**.
2. In the mobile WeType app open *Cross-device paste* and show the 6-digit code.
3. Enter the code in the QAM panel (or on `http://<deck-ip>:59271/wetype.html` from your phone) and press **Pair**.
4. Text copied on the phone reaches the Deck within 90 s; press **Sync now** for an immediate pull.
5. Text copied on the Deck is pushed to the phone as well.

Notes:

- The Ctrl/right-click paste trigger is disabled (no `/dev/input` access); freshness comes from the 90 s poll plus **Sync now**.
- The clipboard backend is auto-detected (`wl-clipboard` first, then `xclip`) and can be forced in the WeType settings tab.
- **Stock SteamOS has neither `wl-clipboard` nor `xclip`**: the plugin then uses the bundled `bin/xclip` adapter, which hands the text to the QAM and the existing Steam client clipboard path. That mode supports **phone -> Deck** only; **Deck -> phone** needs a readable system clipboard tool (`xclip`/`xsel`/`wl-clipboard`). The settings tab's environment check shows the active delivery mode.
- In Game Mode only X11/Proton games share this clipboard; the Steam UI (CEF) clipboard is unaffected.
- Text only; images and files are not supported.
- If the panel reports "sync component not installed", the package is missing `bin/wxclipd`; use a release from [Releases](https://github.com/nirvanaxuan001/xclip-deck/releases) (see `bin/README.md`).

## Prerequisites

- **Decky Loader** installed on the Steam Deck ([guide](https://github.com/SteamDeckHomebrew/decky-loader)).
- For WeType sync: the mobile WeType app is logged in with *Cross-device paste* enabled, and the Deck has internet access.

## Installation

1. Download the latest plugin ZIP from [Releases](https://github.com/nirvanaxuan001/xclip-deck/releases).
2. Open the Quick Access Menu (QAM) on the Deck -> Decky -> Settings (gear icon).
3. Enable **Developer Mode** if needed.
4. Click **Install Plugin from ZIP** and pick the file.
5. **XClip Deck** appears in the QAM.

> Releases are built by CI when a `v*` tag is pushed (see `.github/workflows/release.yaml`). If no release exists yet, download the `xclip-deck` artifact from a `Build` run instead.

> If **Friendeck** is still installed, it is a separate plugin. Uninstall it first so both do not fight over port 59271.

## Quick start

1. Open the QAM, find **XClip Deck**, enable **File Transfer Service**.
2. The panel shows a QR code and URL; scan it or open the URL on your phone/PC.
3. **Upload files**: click or drag files into the upload area.
4. **Send text**: type in the web text box; the Deck can then copy it.
5. **Manage files**: use the *File Manager* tab in the web UI.
6. **Clipboard sync**: follow the WeType section above.

Files are saved to `~/Downloads` by default (configurable).

## Settings

The in-plugin settings page has these tabs:

- **UI**: show/hide QR code, URL and transfer history; interface language.
- **Transfer**: auto-copy received text, choose upload path, prevent sleep during transfer, download directory.
- **Port**: change the HTTP port (default 59271).
- **WeType**: enable switch, fallback poll interval, clipboard backend (auto/Wayland/X11), device name, environment self-check, service log.

## Known limitations

- Devices must share a LAN; transfer speed depends on Wi-Fi/router, and resumable uploads are not supported.
- Clipboard sync is text-only and relies on an unofficial protocol; upstream changes may break it.
- In Game Mode the clipboard is only guaranteed inside X11/Proton games; the Steam UI (CEF) clipboard is unaffected.
- A modern browser is required.

## Troubleshooting

**Service toggle does nothing / panel shows an error?**
- The watchdog detects and recycles a wedged listener (up to 5 backoff retries).
- If the panel says the port is in use, check `ss -ltnp | grep 59271`; you can change the port in settings.
- Logs: `~/homebrew/logs/xclip-deck/wxclipd.log` and `/tmp/xclip-deck.log`.

**Cannot reach the web page?**
- Confirm the phone and Deck are on the same Wi-Fi, the Deck is awake, then toggle the service off/on.

**WeType pairing fails?**
- The code expires in about 60 s; generate a new one on the phone.
- "Sync component not installed" means `bin/wxclipd` is missing; "backend unavailable" means `wl-clipboard`/`xclip` is missing.
- **WeType -> Environment check** in settings shows the binary path, clipboard tools, resolved backend and runtime env.

## Development

```sh
# Frontend (QAM panel)
pnpm install
pnpm run build          # output in dist/

# Python tests (requires aiohttp)
python3 -m unittest discover -s test -p 'test_[lw]*.py' -v

# wxclipd binary
./tools/build_wxclipd.sh          # native build on Linux
./tools/build_wxclipd_local.sh    # macOS without Docker: conda zig + rust-std cross build
```

CI in `.github/workflows/`: `build.yaml` runs the tests and packages the plugin (verifying and shipping the committed `bin/wxclipd`), `wxclipd.yml` rebuilds the binary, `release.yaml` publishes releases.

Cutting a release:

```sh
git tag -a v1.0.0 -m "XClip Deck v1.0.0"
git push origin v1.0.0     # CI builds and creates the Release with an installable ZIP
```

## License

GPL-3.0, inherited from upstream — see [LICENSE](LICENSE). The bundled `wxclipd` and its protocol layer are MIT / Apache-2.0, see [wetype/VENDOR.md](wetype/VENDOR.md).

## Credits

- **Friendeck / Decky-send** (Panyiwei) — upstream project; file transfer, file manager and media management come from it.
- **Decky Loader** — plugin runtime.
- **[wetype-clipboard-sync-linux](https://github.com/YuleBest/wetype-clipboard-sync-linux)** — Linux implementation of the WeType cross-device paste protocol (`wxclipd`, MIT).
- **[wx-ime-sdk](https://github.com/mkdir700/wx-ime-sdk)** — protocol layer (Apache-2.0).
- **React Icons** & **QRCode.react** — UI components.

---

*Disclaimer: This plugin is provided "as is"; the author is not responsible for any data loss or damage caused by using it. The WeType channel is an unofficial implementation — use it only with your own devices and accounts, and comply with the applicable terms of service.*
