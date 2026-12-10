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
| CI | `.github/workflows/wxclipd.yml` | uploads the binary artifact |
| CI (release) | `.github/workflows/build.yaml` | rebuilds `wxclipd` and injects it into the plugin zip before packaging |

The local macOS script needs `conda`, Xcode command line tools and `llvm-ar`
(Homebrew `llvm`); it downloads `protoc` if missing. All build state stays in
`./.dbuild` and `./.conda-pkgs`, both git-ignored.

See `../wetype/VENDOR.md` for the pinned upstream revision, licenses and the
exact runtime flags.
