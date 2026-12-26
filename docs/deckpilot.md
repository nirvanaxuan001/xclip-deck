# DeckPilot · 游戏模式 MCP 预览

首次安装后默认关闭。只在 Deck 本机 127.0.0.1:59272 监听，独立于文件服务。无需打开 59271。此版没有公网入口、Tailscale、OAuth 或安卓 ChatGPT 自动接入。

## 先在 Deck 上验证

1. 在游戏模式的 Decky 面板打开 XClip Deck → DeckPilot → 连接设置与自检。检查 Gamescope 会话套接字、gamescopectl 和 xdotool 三个指示项。它们只表示检测到对应文件。
2. 在不含敏感信息的界面点击「测试截图并丢弃」。插件请求 Gamescope 全图层截图，在私有临时目录检查 PNG 文件头和结尾后清理。此步骤不会把图片交给客户端。成功只表示拿到了 PNG，需另行验证图层。缺失组件时无需关闭 SteamOS 只读保护。
3. 若需要接入 MCP，先选「只读」并确认。授权有效期十分钟，休眠计入时长。显示令牌后 25 秒内暂停截图和按键。不要把令牌发到聊天、粘贴到网页或存入仓库。客户端可能保存或上传返回的图片。
4. 在面板点「立即停止并撤销」可中断会话。再次开启时会换新令牌。不要在输入密码、支付或处理私密内容时开启。当前没有自动识别敏感页面的功能。

## 客户端

本机使用支持 Streamable HTTP 的 MCP 客户端。若已有通过身份验证的 SSH 连接，可在运行 MCP 客户端的电脑开启临时隧道（替换 DECK_IP，用户名按实际情况调整）。

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:59272:127.0.0.1:59272 deck@DECK_IP
```

在客户端配置 HTTP 地址 `http://127.0.0.1:59272/mcp`。在客户端的凭据设置中填写短期 Bearer 令牌。只支持非浏览器客户端，拒绝带 Origin 的请求。不要将任一端口暴露到公网。隧道只对运行该隧道的电脑生效。结束后关闭隧道。

可选的 Codex CLI 配置示例。在客户端环境中通过安全输入设置 DECKPILOT_TOKEN，令牌轮换后重新加载客户端。

```toml
[mcp_servers.deckpilot]
url = "http://127.0.0.1:59272/mcp"
bearer_token_env_var = "DECKPILOT_TOKEN"
```

| 工具 | 行为 |
| --- | --- |
| deck_status | 会话剩余秒数、权限、最近请求名和本机组件检测 |
| deck_screenshot | 请求 gamescopectl screenshot 的 full_composition 模式，返回 PNG，最大 8 MiB |
| deck_stop | 立即撤销令牌，随后停止监听 |
| deck_press | 仅控制模式，key 可选 up、down、left、right、confirm、back |
| deck_back | 仅控制模式，向前台发送 Escape |

导航依赖 /usr/bin/xdotool 和 X11 焦点，confirm 使用 Return。不会创建虚拟手柄。Steam UI 是否接收按键需真机验证，发送成功不代表目标界面已改变。请先在安全页面测试单个方向键，确认焦点再继续。截图与按键串行执行，两次开始时间至少间隔 400 毫秒。无任意命令、坐标点击或宏执行工具。
