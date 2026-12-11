# Runtime binaries

`wxclipd` (the WeType clipboard daemon) is shipped here as a prebuilt **x86_64
Linux** ELF so the plugin works out of the box on SteamOS.

| File | Contents |
| --- | --- |
| `wxclipd` | x86_64 Linux ELF, dynamically linked against glibc (≤ 2.30 symbols), OpenSSL linked in statically, ~11 MB |
| `wxclipd.sha256` | checksum of the committed binary |

Verify the committed binary:

```sh
shasum -a 256 -c bin/wxclipd.sha256    # macOS
sha256sum -c bin/wxclipd.sha256        # Linux
file bin/wxclipd                       # ELF 64-bit ... x86-64
```

## Rebuilding

| Host | Command | Notes |
| --- | --- | --- |
| Linux | `./tools/build_wxclipd.sh` | straight `cargo build --release` |
| macOS (no Docker) | `./tools/build_wxclipd_local.sh` | conda `zig` + conda `rust-std` for linux, everything under `./.dbuild`; ~10 min cold |
| CI (artifact) | `.github/workflows/wxclipd.yml` | rebuilds the binary and uploads it, so you can refresh the committed file |
| CI (build/release) | `.github/workflows/build.yaml`, `release.yaml` | **ship the committed binary as-is** (sha256 verified) — no rebuild, so the released ZIP matches what is in the repo |

The local macOS script needs `conda`, Xcode command line tools and `llvm-ar`
(Homebrew `llvm`); it downloads `protoc` if missing. All build state stays in
`./.dbuild` and `./.conda-pkgs`, both git-ignored.

Why CI does not rebuild the binary for releases: `ubuntu-latest` produces a
binary that needs **glibc 2.39 + libssl.so.3**, while the committed one targets
**glibc 2.31 with a static OpenSSL** and therefore runs on older SteamOS builds
too. Package jobs only verify `bin/wxclipd` against `bin/wxclipd.sha256`.

See `../wetype/VENDOR.md` for the pinned upstream revision, licenses and the
exact runtime flags.
