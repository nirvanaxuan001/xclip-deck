# XClip Deck - Steam Deck 文件传输 + 微信输入法剪贴板同步

> [DeckPilot 游戏模式 MCP 测试指南](docs/deckpilot.md) · 默认关闭，可选 Tailscale 私网和 Funnel。

[中文](README.md) | [English](README-English.md)

XClip Deck 是一个 Decky Loader 插件：用手机浏览器给 Steam Deck 传文件、管理文件，并把微信输入法的
「跨设备粘贴」接到 Deck 的剪贴板上。它是 [Friendeck](https://github.com/panyiwei-home/Friendeck)
的衍生版本，在保留原有文件传输能力的基础上，重写了服务端生命周期，并新增了微信输入法剪贴板通道。

![License](https://img.shields.io/badge/license-GPL--3.0-blue.svg)
![Platform](https://img.shields.io/badge/platform-Steam%20Deck-orange.svg)

> 开发分支新增[手机录屏与剪贴板历史（实验性）](docs/studio-preview.md)。录屏需要系统提供 GStreamer 和 VA-API 组件，SteamOS 实机兼容性待验证。

## 目录

- [与上游的关系（Fork 来源）](#与上游的关系fork-来源)
- [界面预览](#界面预览)
- [核心功能](#核心功能)
- [微信输入法剪贴板同步](#微信输入法剪贴板同步)
- [先决条件](#先决条件)
- [安装](#安装)
- [快速开始](#快速开始)
- [设置说明](#设置说明)
- [已知限制](#已知限制)
- [故障排除](#故障排除)
- [开发与构建](#开发与构建)
- [许可证](#许可证)
- [致谢](#致谢)

## 与上游的关系（Fork 来源）

本项目是 **Friendeck**（早期名为 **Decky-send**，作者 Panyiwei）的 fork：

- 上游仓库：<https://github.com/panyiwei-home/Friendeck>
- 本仓库：<https://github.com/nirvanaxuan001/xclip-deck>
- 许可证沿用上游的 GPL-3.0

相比上游，本 fork 的主要改动：

| 改动 | 说明 |
| --- | --- |
| **服务端自愈** | 重写启动/停止/watchdog：修正监听 socket 的归属、健康检查改用 `GET /api/health`、卡死时自动回收并重启，不再需要重启 Deck |
| **微信输入法剪贴板** | 新增 WeType「跨设备粘贴」通道：内置 `wxclipd`、配对码绑定、默认 90 秒轮询、一键「立即同步」 |
| **网页配对入口** | 远程网页新增 `/wetype.html` 与悬浮入口，手机上就能完成绑定 |
| **品牌与数据隔离** | 更名为 XClip Deck，日志/数据目录/通知均独立，可与上游版本共存而不冲突 |
| **二进制分发** | 插件包内置 Linux x86_64 的 `wxclipd`，Deck 端无需编译或额外安装 |

> 微信输入法通道依赖社区还原的非官方协议（见 `wetype/VENDOR.md`），与腾讯/微信无关联，官方改版后可能失效。
> 文件传输、文件管理、媒体管理等其余功能来自上游 Friendeck。

## 界面预览

<img width="1024" height="50%" alt="XClip Deck 界面" src="https://github.com/user-attachments/assets/8ba29128-50e4-4217-8e8a-81410c7758de" />

> 截图为上游版本的界面；本 fork 新增的「微信输入法」面板与 `/wetype.html` 配对页尚未更新截图。

## 核心功能

- **微信输入法剪贴板同步** - 手机复制 → Deck 粘贴，Deck 复制 → 手机可见。默认 90 秒兜底轮询，随时可「立即同步」主动拉取；支持在 QAM 或手机网页输入 6 位配对码完成绑定、查看/解绑已绑定设备。
- **服务端自愈，不用重启 Deck** - HTTP 服务卡住（端口占用但无响应）时会被看门狗检测并自动回收重启；端口被其它进程占用时面板会给出明确报错，而不是假装启动成功。
- **局域网无线传输** - 手机或电脑浏览器直接把文件传到 Deck 的下载目录，支持拖拽、分块上传与完整性校验。
- **Web 文件管理器** - 无需切到桌面模式：浏览、复制粘贴、下载到本地、加入 Steam 库、重命名、解压、置顶。
- **媒体管理** - 集中浏览 Deck 截图与视频，多选后批量下载。
- **文本剪贴板** - 在网页里输入长文本发给 Deck，解决手柄打字难题；可开启「收到文本后自动复制到剪贴板」。
- **扫码即连 / 无需客户端** - 插件生成二维码与地址，接收端只需要一个现代浏览器。
- **网页终端**（上游功能）- 在网页里执行命令并查看输出，便于应急排查。

## 微信输入法剪贴板同步

> 依赖随插件分发的 `wxclipd`（微信输入法「跨设备粘贴」协议的开源 Linux 实现，见 `wetype/VENDOR.md`）。

1. 在 QAM 面板打开 **微信输入法 → 启用剪贴板同步**。
2. 手机微信输入法 →「跨设备粘贴」→ 显示 6 位配对码。
3. 在 QAM 输入配对码点「绑定」；也可用手机浏览器打开 `http://<Deck IP>:59271/wetype.html` 输入。
4. 手机复制文本后，Deck 会在 90 秒内拿到；急用时按「立即同步」立刻拉取。
5. Deck 上复制的文本同样会同步到手机。

说明：

- 默认关闭 `Ctrl/右键即时拉取`（不读 `/dev/input`），同步时效靠 90 秒轮询 +「立即同步」。
- 剪贴板后端自动选择：优先 `wl-clipboard`，其次 `xclip`；可在设置页「微信输入法」标签里切换。
- **SteamOS 默认既没有 `wl-clipboard` 也没有 `xclip`**：插件会启用内置的 `bin/xclip` 适配器，把拉取到的文本交给 QAM，用现有「复制」链路（Steam 客户端剪贴板）写入。此时只支持 **手机 → Deck**；**Deck → 手机**需要系统里有可读的剪贴板工具（`xclip`/`xsel`/`wl-clipboard`），设置页「环境自检」会显示当前投递方式。
- Game Mode 下只保证与 X11/Proton 游戏互通；Steam UI（CEF）的剪贴板不受 xclip 影响。
- 只同步纯文本，图片/文件不支持。
- 若面板提示「同步组件未安装」，说明安装包缺少 `bin/wxclipd`，请使用 [Releases](https://github.com/nirvanaxuan001/xclip-deck/releases) 里的发布包（见 `bin/README.md`）。

## 先决条件

- Steam Deck 已安装 **Decky Loader**（[安装指南](https://github.com/SteamDeckHomebrew/decky-loader)）。
- 微信输入法同步需要：手机端已登录微信输入法并开启「跨设备粘贴」，Deck 与手机能访问外网。

## 安装

1. 从 [Releases](https://github.com/nirvanaxuan001/xclip-deck/releases) 下载最新的插件 ZIP。
2. 在 Deck 上打开快速访问菜单 (QAM) → Decky → 设置（齿轮图标）。
3. 如未启用，先打开「开发者模式」。
4. 点击「从 ZIP 安装插件」并选择该 ZIP。
5. 安装完成后 QAM 中会出现 **XClip Deck**。

> Release 由 CI 在推送 `v*` tag 时自动构建（见 `.github/workflows/release.yaml`）。如果还没有 Release，也可以在 Actions 的 `Build` 运行里下载 `xclip-deck` artifact 临时安装。

> 如果此前装过 **Friendeck**，它和本插件是两个独立插件，建议先卸载旧版，避免同时运行抢占 59271 端口。

## 快速开始

1. 打开 QAM，找到 **XClip Deck**，开启「文件传输服务」。
2. 面板会显示二维码和地址；手机扫码或在电脑浏览器输入该地址。
3. **传文件**：点选或拖拽文件到网页上传区。
4. **发文本**：在网页文本框输入内容发送，Deck 端即可复制。
5. **管理文件**：在网页的「文件管理」标签页操作。
6. **同步剪贴板**：按上面的「微信输入法剪贴板同步」完成绑定。

文件默认保存在 Deck 的 `~/Downloads`（可在设置里修改）。

## 设置说明

QAM → 设置（插件内）分为几个标签页：

- **界面**：二维码/URL/传输历史的显示开关、界面语言。
- **传输**：收到文本自动复制、上传前选择路径、传输期间阻止休眠、下载目录。
- **端口**：修改 HTTP 服务端口（默认 59271）。
- **微信输入法**：启用开关、兜底轮询间隔、剪贴板后端（自动/Wayland/X11）、设备名、环境自检、服务日志。

## 已知限制

- 设备必须处于同一局域网；文件传输速度受 Wi-Fi 与路由器性能限制，暂不支持断点续传。
- 剪贴板同步只支持纯文本，且依赖非官方协议，官方改版后可能失效。
- Game Mode 下剪贴板只在 X11/Proton 游戏内保证可用，Steam UI（CEF）的剪贴板不受影响。
- 浏览器需要支持现代 Web 标准。

## 故障排除

**服务开关没反应 / 面板显示异常？**
- 新版会自动检测卡死的监听并回收重启（watchdog，最多 5 次退避重试）。
- 若面板显示「端口被占用」，用 `ss -ltnp | grep 59271` 确认占用进程；换端口可在设置里修改。
- 仍无法恢复时查看 `~/homebrew/logs/xclip-deck/wxclipd.log` 与 `/tmp/xclip-deck.log`。

**无法访问网页？**
- 确认手机与 Deck 在同一 Wi-Fi、Deck 未休眠，尝试重新开关「文件传输服务」。

**微信输入法绑定失败？**
- 配对码有效期约 60 秒，过期请重新在手机上生成。
- 面板提示「同步组件未安装」说明缺少 `bin/wxclipd`；面板提示后端不可用说明系统缺 `wl-clipboard`/`xclip`。
- 在设置页「微信输入法 → 环境自检」可看到二进制路径、剪贴板工具、实际后端与运行环境变量。

## 开发与构建

```sh
# 前端（QAM 面板）
pnpm install
pnpm run build          # 产物在 dist/

# Python 测试（需要 aiohttp）
python3 -m unittest discover -s test -p 'test_[lw]*.py' -v

# wxclipd 二进制
./tools/build_wxclipd.sh          # Linux 本机直接编译
./tools/build_wxclipd_local.sh    # macOS 无 Docker：conda zig + rust-std 交叉编译
```

CI 见 `.github/workflows/`：`build.yaml` 跑测试并打包插件（校验并使用仓库内置的 `bin/wxclipd`），`wxclipd.yml` 用于重新构建二进制，`release.yaml` 负责发版。

发版：

```sh
git tag -a v1.0.0 -m "XClip Deck v1.0.0"
git push origin v1.0.0     # CI 会构建并创建 Release，附件为可安装的 ZIP
```

## 许可证

本项目沿用上游的 GPL-3.0，详见 [LICENSE](LICENSE)。内置的 `wxclipd` 与其协议层使用 MIT / Apache-2.0，见 [wetype/VENDOR.md](wetype/VENDOR.md)。

## 致谢

- **Friendeck / Decky-send**（Panyiwei）—— 本项目的上游，文件传输、文件管理器、媒体管理等能力来自它。
- **Decky Loader** —— 插件运行环境。
- **[wetype-clipboard-sync-linux](https://github.com/YuleBest/wetype-clipboard-sync-linux)** —— 微信输入法跨设备粘贴的 Linux 实现（`wxclipd`，MIT）。
- **[wx-ime-sdk](https://github.com/mkdir700/wx-ime-sdk)** —— 协议层实现（Apache-2.0）。
- **React Icons** & **QRCode.react** —— UI 组件。

---

*免责声明：本插件按“原样”提供，作者不对因使用本插件导致的数据丢失或损坏承担责任。微信输入法通道为非官方实现，请仅用于自己的设备与账号，并遵守相关服务条款。*
