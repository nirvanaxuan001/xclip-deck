# DeckPilot Beta 14 · 手机配对与真机验收

## 用手机配对

1. 在 Deck 开启只读会话并连接公网 Funnel。已有登录状态时通常无需再扫码。仅在可信环境开启，公网会公开域名和配对入口。
2. 把面板的 HTTPS MCP 地址交给云端助手，说「连接 Deck」。客户端会发来一个有效期最长至本次会话结束的链接。只打开自己刚刚请求的链接，核对域名、请求码与权限。不要转发链接。
3. 点击 Deck 上的「显示远程配对码」，在手机配对页输入 8 位码并确认。请勿发到聊天。显示码后等 25 秒再试截图，可保持快捷菜单打开。
4. 云端自动领取一次性授权并验证工具列表。没有定时断开。授权持续至主动撤销或服务退出。输错 5 次需断开远程连接再开启。随时可在 Deck 停止并撤销。

## 换对话

让新对话在同一工作区读取 AGENTS.md，使用 tools/deckpilot.py status 检查状态。其他机器可检出 GitHub 的 feature/deckpilot-mcp 分支，使用 Python 3 标准库客户端重新配对。不会自动将工具安装到所有 ChatGPT 对话。客户端在 ~/.cache/xclip-deck/client.json 保存当前连接，权限 0600，同一系统账号下的进程可读取。撤销后可用 forget 清理本机记录。截图需单独清理。

下文的 OAuth 客户端配置仅供需要使用第三方客户端时参考。

在 Decky 从 ZIP 安装 GitHub 预发布附件。进入游戏模式 → 快速访问菜单（QAM）→ XClip Deck → DeckPilot · MCP。服务默认关闭，不需要开启 XClip 文件服务。建议测试期间关闭文件服务，尤其避免在非可信网络开放原有文件管理和终端。

## 端口与自检

XClip 文件服务默认使用 TCP 59271。MCP 只监听本机，首选 59273，并避开 Friendeck 的 59272 和已配置的文件服务端口。首选端口被占用时自动选空闲端口，实际值以 DeckPilot 面板为准。私网与 Funnel 地址不变。使用 SSH 时只需将下方转发规则最右侧的目标端口改为实际值。

## 先验证本机

1. 记录游戏模式套接字、gamescopectl、xdotool 的检测结果。只表示文件存在。打开无私人信息的页面，点击「测试截图并丢弃」。成功表示已拿到完整 PNG 文件，图层内容另行确认。不要关闭 SteamOS 只读保护。
2. 选择只读，确认开启，使用完请手动停止。只读允许读取完整屏幕、可见控件文字及手柄绑定。不要在付款、私聊、输入密码或展示个人信息时开启。
3. 若已有本机 MCP 客户端或 SSH 隧道，直接使用下方的本地连接步骤。远程测试则继续下一节。未开启远程连接时不会启动 Tailscale。

## 从远端连接

1. 在面板中点「连接 Tailscale 私网」，首测优先用此方式。确认后由内置 pilotnet 以独立节点身份运行。使用自己的手机扫描登录二维码，在 Tailscale 允许加入设备。需启用 MagicDNS 和 HTTPS 证书。私网访问要求调用工具的机器也能访问该 Tailnet，只有手机加入不能让云端客户端获得访问权。
2. 要测试云端 MCP，先断开私网，再明确选择「连接公网 Funnel」。需账号、网络和 tailnet 策略允许 [Funnel](https://tailscale.com/kb/1223/funnel)。Funnel 会公开 HTTPS 地址，证书域名可见。网关仅提供 OAuth 和 /mcp，不代理文件服务。不要对外转发文件服务端口或本机 MCP 端口。
3. 在支持 Streamable HTTP、动态客户端注册、OAuth 授权码 + PKCE S256 的客户端新建远程 MCP。填写面板显示的完整 https://…ts.net/mcp。二维码为地址文本，直接用浏览器打开可能显示未授权。首次签发证书需要时间。
4. 客户端打开授权网页后，核对网页域名与面板一致、回调地址属于发起连接的客户端。在 Deck 上显示远程配对码，只在该授权页输入 8 位码。绝不把登录二维码、授权码、令牌或含它们的截图发给 AI。五次输错或配对中断时断开远程连接再开启。
5. 显示码后等 25 秒再请求截图。截图不检查菜单、锁屏或敏感页面，可能包含隐私内容。控件和输入操作仍检查这些状态。检测只覆盖 Decky 可见的部分页面，不能可靠识别所有游戏和系统弹窗。
6. 一次连接只发一个授权，最长到本机会话结束，不提供 refresh token。重新开启网关后需重新注册，客户端若缓存了旧注册信息请删除旧连接再添加。支持 ChatGPT 的 https://chatgpt.com/connector_platform_oauth_redirect、Claude 的 https://claude.ai/api/mcp/auth_callback 和带端口的 HTTP 回环 IP 回调 /、/callback、/oauth/callback。其他地址默认拒绝。手机 App 是否能添加此类连接器取决于客户端和账户设置。当前对话不会自动接入。

## 一次集中验收

| 检查 | 操作 | 通过标准 |
| --- | --- | --- |
| 只读隔离 | tools/list、deck_status | 只读只有状态、截图、控件列表、布局读取、停止五项 |
| 画面 | 在主页、设置、游戏内 Steam 覆盖层分别调用 deck_screenshot | 图层正确、文字可读。展开 QAM 再截一张，确认侧边栏是否在画面里 |
| 私网与公网 | 分别建立连接并调用 deck_status | 仅正确配对后可用，断开后旧授权失效 |
| 导航 | 停止，再启动控制模式并重新配对。依次调用 deck_navigate 到 library、settings，deck_ui_tree，再用 deck_press 向下和 deck_back | 核对实际页面变化，不只看返回成功 |
| 控件 | 从最新控件树取一个无风险节点，用 deck_click 激活 | 文本或位置遮挡变化、节点已用、超过 15 秒时拒绝 |
| 手柄 | 用下面的流程改一个可恢复的测试布局 | 原值与预览一致，拒绝旧方案，确认后回读，退出重进核实保存 |
| 停止 | 超过十分钟验证仍能连接，再测试本机立即停止和 deck_stop | 旧客户端无法操作，端口关闭，远程进程退出 |

首次验收反馈只需提供 SteamOS 和 Steam 客户端版本、LCD/OLED、失败步骤、脱敏错误提示。不要贴授权页面。

## Steam Input 流程

先复制一份测试布局，记下原值。使用已绑定单个游戏手柄按钮的 L4、R4、L5 或 R5。Steam UI 内部接口随客户端变化，优先选择非关键单机游戏。以下为给 MCP 客户端的操作示例。

1. 调用 controller_open，参数 app_id 为实际 Steam 游戏编号。若只打开了布局页，进入编辑布局，选择基础动作集。
2. controller_read 使用相同 app_id。null 表示没有简单绑定或无法识别。预览、继承、多重绑定、动作层和空背键不自动写入。
3. controller_preview 使用 app_id、button 和 target，例如 L4 改为 B。目标可选 A、B、X、Y、LB、RB、L3、R3、Up、Down、Left、Right。
4. 本人在 DeckPilot 面板核对游戏、动作集和旧值后批准，收起 QAM。客户端调用 controller_apply 并传入预览返回的 plan。每次批准只消费一次。失败时先核实结果，不自动重试。
5. 回读通过仅说明编辑器中显示新值。退出重进检查保存和 Steam Cloud 同步。会话内如需撤销，保持原动作集，调用 controller_undo_preview，重新批准后用新 plan 调用 controller_apply。仅保留最近一次成功回读的修改，不替代布局备份。

界面工具只返回当前 Steam 文档的可见控件子集，不解析任意游戏内部 UI。导航页为 home、library、settings、steam、qam、close。打开 QAM 后请用实体按键收起。按键工具使用 xdotool 或 SteamClient.Input 键盘接口，仅支持方向、确认和返回，不包含任意脚本或游戏宏。

## 本地连接

支持非浏览器 MCP 客户端。若已有 SSH，可在客户端电脑运行以下命令，将 DECK_IP 替换为 Deck 地址。

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:59273:127.0.0.1:59273 deck@DECK_IP
```

客户端连接 http://127.0.0.1:59273/mcp，凭据使用面板显示的本机 Bearer 令牌。本机端口不接受有 Origin 的浏览器请求。可选 Codex CLI 配置如下，在客户端环境中安全设置 DECKPILOT_TOKEN。

```toml
[mcp_servers.deckpilot]
url = "http://127.0.0.1:59273/mcp"
bearer_token_env_var = "DECKPILOT_TOKEN"
```

## 关闭与隐私

「断开远程连接」仅停止网关。本机「立即停止并撤销」同时关闭会话与网关。停止不撤销已经完成的按键或布局修改。Tailscale 登录状态保存在 ~/.local/state/xclip-deck/pilotnet，仅本机用户可读。需要解除设备关联时请在 Tailscale 管理后台移除节点。配对令牌、待批方案和最近八次工具名称仅保存在内存。远端客户端可能保留返回的文字和图片。

## OAuth 2.0 Device Authorization Grant

云端客户端先读取 /.well-known/oauth-authorization-server，在 /oauth/register 注册公开客户端，向 /oauth/device 请求与当前会话匹配的 deck:read 或 deck:read deck:control 权限。助手展示 verification_uri_complete 和 user_code。用户在 /oauth/verify 核对请求并输入 Deck 的 8 位码，授权给客户端。请求码和配对码用途不同。

客户端按 interval 轮询 /oauth/token，遇 slow_down 增加 5 秒，拒绝或过期后停止。可请求注册 refresh_token，网关仅批准 device_code 授权，不续期。原有授权码流程仍可用。两种授权共用本次会话的配对码和失败次数，成功一次即失效。

## 待办 · Steam Input 批量配置与宏生成

- [ ] 让助手一次提交游戏 App ID、动作集、触发键和有序指令，由 Deck 本地生成配置，减少逐键远程操作。
- [ ] 优先验证 Steam Input 编辑、保存和导出接口。评估 VDF 导入方式及 Steam 自动保存、云同步覆盖风险。
- [ ] 写入前展示差异并备份，校验游戏和布局版本，保留无关绑定。写入后重新打开布局核对，支持恢复。
- [ ] 使用独立测试布局验证 L4 依次触发 X、等待 200 毫秒、A、等待 100 毫秒、B。核实实机顺序和时间精度，明确提示不支持的步骤。
