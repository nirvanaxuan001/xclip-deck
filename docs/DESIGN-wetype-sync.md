# 设计方案：服务端自愈 + 微信输入法（WeType）剪贴板同步

> 状态：已实现（M1–M4），二进制构建（M5）见 `.github/workflows/wxclipd.yml`
> 适用仓库：`xclip-deck`（基于上游 Friendeck 的 fork）
> 参考会话：`session-21d90619`（崩溃根因分析）、`session-f9299a47`（wetype 可行性分析）

## 0. 目标与验收口径

| # | 需求 | 验收标准 |
|---|---|---|
| R1 | 修复上游 Friendeck 服务崩溃后无法重启 | 服务被卡住（端口占用但 HTTP 无响应）时：① 开关一次插件即可恢复；② 不改开关时 watchdog 能在 ≤ 60s 内自愈；③ 端口被外部进程占用时 UI 明确报错而**不再假装成功** |
| R2 | 增加微信输入法剪贴板同步，默认 90s | 配对后手机复制 → Deck 在 ≤ 90s 内（或点「立即同步」后 ≤ 5s 内）拿到内容并写入 Deck 剪贴板；Deck 复制 → 手机可见 |
| R3 | WebUI 增加绑定配对码 UI | 手机浏览器与 Deck QAM 都能输入 6 位配对码完成绑定、看到已绑定设备、「立即同步」、解绑 |

约束（用户已确认）：
- 现有「文本传输 → 自动复制剪贴板」链路**不改语义**（在用户的 Deck 上是生效的），wetype 通道优先复用同一套剪贴板后端选择逻辑。
- wxclipd 二进制由 GitHub Actions 构建（musl 静态）并进入仓库/发布包；不在本机交叉编译。

---

## 1. 现状与根因（R1）

### 1.1 已经确认的因果链

一次 `POST /upload-text` 在**唯一的 aiohttp 事件循环线程**上执行以下同步/无超时操作：

| 步骤 | 位置 | 风险 |
|---|---|---|
| `await _emit_decky(...)` | `html_templates.py:246-262` → `_upload-text` `:8411` | `run_coroutine_threadsafe` + `wrap_future` **无超时**；主 loop 一旦进不去就永久挂起 |
| `utils.set_clipboard_text()` | `utils.py:303-376` | `subprocess.run` **无 timeout**，且在 loop 线程上同步执行 |
| `utils.send_system_notification()` | `utils.py:258-296` | loop 线程上 `Popen(fork+exec)` |
| `utils.queue_notification()` | `utils.py:383-410` | 同步读写 JSON |

任何一步卡住 → 该 loop 不再 `accept()`，但监听 socket 仍 bind → `connect()` 仍成功 → 所有"存活检测"都判定"服务正常"。

### 1.2 为什么重启无效

| 编号 | 缺陷 | 位置 |
|---|---|---|
| M1 | socket 由 server 线程 loop 创建，但线程 `finally` 只 `loop.close()`，**从不 `runner.cleanup()`** | `server_manager.py:532-545` |
| M2 | `stop_server` 在 **main loop** 上 `await runner.cleanup()`（跨 loop），异常被吞 | `:717-722` |
| M3 | 之后把 `site/runner/app/server_thread` 全置 `None`，**再无句柄能关 socket** | `:731-737`、`:771-775` |
| M4 | `start_server` 用 TCP `connect()` 判"已在运行"，端口被僵尸监听 → 直接返回 success，**不重新 bind** | `:559-585` |
| M5 | `get_server_status`（只读接口）在健康探测失败时清空 `runner/site/app` 并改写 switch 文件；UI 每 2s 轮询一次 | `:793-860` |
| M6 | watchdog 只改标志位、不重启；`_server_lock` 声明了但从未创建/使用 | `:334-420`、`main.py:68` |
| M7 | start/stop 会从 **3 个不同 loop**（main / switch monitor / watchdog）与 server loop（`_deferred_stop_server`）并发调用 | `:289,297,362`、`html_templates.py:8173` |

结论：进程内已没有任何路径能重建服务，只能靠杀进程（重启 Deck / 禁用再启用插件）。

### 1.3 设计原则

1. **socket 所有权与 loop 绑定**：谁创建谁关闭，`runner.cleanup()` 必须在 server 线程自己的 loop 上执行。
2. **意图与事实分离**：`server_desired`（用户想要什么，落盘 switch 文件）≠ `server_running`（HTTP 真实健康）。
3. **单写者**：所有 start/stop/restart 串行化到 **main loop** 上的一个 `asyncio.Lock`，其它线程/loop 通过 `run_coroutine_threadsafe` 提交。
4. **健康判定用 HTTP**（`/api/health`，带超时），不用 TCP connect。
5. **只读接口不得改状态**。
6. **HTTP handler 不阻塞**：所有可能阻塞的调用走 `asyncio.to_thread` 或带超时。

---

## 2. R1 实现设计

### 2.1 新增 `/api/health`

```python
# html_templates.py
async def handle_health(request, plugin):
    return web.json_response({
        "status": "ok",
        "plugin": "xclip-deck",
        "pid": os.getpid(),
        "uptime_s": int(time.time() - plugin.server_started_ts),
        "wetype": plugin_wetype_state,   # running | stopped | unpaired
    })
```
注册在 catch-all 之前（`server_manager.py:1091` 附近）。`/api/` 前缀已被 `_REMOTE_WEB_RESERVED_PREFIXES` 保留，不会与 Flutter SPA fallback 冲突。

### 2.2 server 线程自持有（M1/M3）

```python
def start_server_thread(plugin):
    loop = asyncio.new_event_loop()
    plugin.server_loop = loop
    plugin.server_thread_id = threading.get_ident()
    try:
        loop.run_until_complete(start_server_async(plugin))   # 建 runner/site，记录 sockets
        if not stop_event.is_set():
            loop.run_until_complete(_wait_for_stop_event(stop_event))
    finally:
        # 关键：在自己的 loop 上清理，先关监听再关 loop
        try:
            if plugin.runner is not None:
                loop.run_until_complete(asyncio.wait_for(plugin.runner.cleanup(), 5))
        except Exception as e: log(...)
        finally:
            plugin.runner = plugin.site = None      # 只在本线程内清
            _cancel_pending(loop); loop.close()
```
`start_server_async` 结束后把 `site._server.sockets` 复制到 `plugin.server_sockets`（用于最后的强制释放）。

### 2.3 stop：先优雅、再强制、最后如实报告（M1/M2/M3）

```python
async def _stop_locked(plugin, *, force=False):
    plugin.server_desired = False
    stop_event.set()
    # 1) 请求 server loop 自己 cleanup（跨 loop 只投递协程，不直接 await 对象）
    fut = run_coroutine_threadsafe(_cleanup_on_server_loop(plugin), plugin.server_loop)
    await asyncio.wait_for(asyncio.wrap_future(fut), 6)      # 超时不算失败，继续降级
    # 2) 等线程退出（在线程里 join，避免阻塞 main loop）
    await asyncio.to_thread(thread.join, 5)
    thread_alive = thread.is_alive()
    # 3) 仍存活 → 强制关底层 socket（socket.close 是 OS 级操作，可跨线程）
    if thread_alive:
        await asyncio.to_thread(_force_close_sockets, plugin.server_sockets)
    # 4) 以"端口是否真的释放 + 健康探测失败"为准
    released = await asyncio.to_thread(utils.wait_for_port_release_sync, port, 3)
    if not released:
        plugin.last_error = "端口仍被占用，可能是外部进程"
        return {"status": "error", ...}          # 不再谎报成功
    # 5) 只有确认释放后才清句柄
    ...
```
- `wait_for_port_release` 改为同步版本在线程里跑。
- 用户意图（switch 文件）立即写 `0`，避免 watchdog 反复拉起。

### 2.4 start：健康探测 + 僵尸回收 + 明确报错（M4）

```python
async def _start_locked(plugin, port):
    healthy = await asyncio.to_thread(probe_health, port)     # GET /api/health, 1.5s
    if healthy:
        return {"status": "success", "message": "服务器已在运行"}   # 采纳外部实例
    if await asyncio.to_thread(utils.is_port_in_use, port, 0.5, 1):
        # 端口占用但不健康：先尝试回收"自己的"僵尸
        if plugin.server_sockets or (plugin.server_thread and plugin.server_thread.is_alive()):
            await _force_stop_locked(plugin)
        if await asyncio.to_thread(utils.is_port_in_use, port, 0.5, 1):
            return {"status": "error", "message": f"端口 {port} 被其它进程占用（ss -ltnp | grep {port}）"}
    spawn_thread_and_wait_health(port, timeout=config.SERVER_STARTUP_TIMEOUT)
```
- 启动成功的标志从"端口可 connect"改成"`/api/health` 返回 200"。
- 启动失败时**不再**静默把 `site/runner` 置 None。

### 2.5 串行化（M7）

```python
def init_lifecycle(plugin):        # 在 _main 里调用
    plugin._lifecycle_lock = asyncio.Lock()
    plugin.main_loop = asyncio.get_running_loop()

async def run_on_main_loop(plugin, coro_factory):
    target = getattr(plugin, "main_loop", None)
    current = asyncio.get_running_loop()
    if target and target.is_running() and target is not current:
        fut = asyncio.run_coroutine_threadsafe(coro_factory(), target)
        return await asyncio.wrap_future(fut)
    return await coro_factory()

async def start_server(plugin, port):        # 公开入口（任何 loop 都可调）
    return await run_on_main_loop(plugin, lambda: _start_locked(plugin, port))
```
- switch monitor / watchdog 线程改为在各自 loop 上 `run_until_complete(run_on_main_loop(...))`。
- `html_templates.handle_system_control`（跑在 server loop）同样走这个入口。
- 删除 `_deferred_stop_server` 的"先改状态再延迟"逻辑，改为直接调用统一入口。

### 2.6 `get_server_status` 只读（M5/M6）

```python
async def get_server_status(plugin):     # 不再写 switch、不再清句柄
    port_open, healthy = await asyncio.to_thread(probe_both, port)   # 并行/短超时
    return {..., "running": healthy, "port_in_use": port_open,
            "desired": plugin.server_desired, "thread_alive": ...,
            "last_error": plugin.last_error, "wetype": ...}
```
UI 侧：`running=false && desired=true` → 显示"服务异常，正在尝试恢复 / 点此重试"。

### 2.7 watchdog 改为有限次自愈

```
每 10s（deep_idle 30s）：
  if desired and not healthy:
      failure_streak += 1
      if failure_streak >= 2 and now > next_retry_at:
          restart_server()  # 走 run_on_main_loop，内部 force stop + start
          next_retry_at = now + backoff(30,60,120,300)
  else:
      failure_streak = 0; next_retry_at = 0
```
日志写清 `watchdog: restart attempt 2/5 (port 59271 unhealthy)`；5 次失败后停止重试并置 `last_error`，UI 明确提示。

### 2.8 handler 不阻塞（R1 的"不再复现"）

- `_emit_decky`：`await asyncio.wait_for(asyncio.wrap_future(fut), 2.0)`，超时只记日志。
- `handle_text_upload`：`set_clipboard_text` / `send_system_notification` / `queue_notification` 改为 `await asyncio.to_thread(...)`；**函数内部逻辑一行不改**（用户已确认现有复制链路有效）。
- `start_server` 的等待循环、`get_server_status` 的探测、`wait_for_port_release` 全部 `to_thread`。
- 额外保护：`/upload-text` 整体 `asyncio.timeout(20)`，超时返回 503 并记录。

> 结果：即使某个外部工具再次挂死，最多损失一个 worker 线程，HTTP 服务仍然可用；watchdog 仍能接管。

---

## 3. R2 设计：WeType 剪贴板同步

### 3.1 选型与事实依据

- 微信输入法无 Linux 客户端，但官方"跨设备粘贴"协议已被开源还原：[`YuleBest/wetype-clipboard-sync-linux`](https://github.com/YuleBest/wetype-clipboard-sync-linux)（MIT，协议层 `wx-ime-sdk` Apache-2.0），2026-10 与官方 Android 版实测互通。
- 我们 vendor 它的守护进程 `wxclipd`，**只调用其 CLI/控制套接字**，不修改上游代码。
- 关键事实（读源码确认，commit `d6160d5`）：
  - `--poll-interval S`：远端兜底轮询，默认 90s → 正好满足"默认 90s 同步"。
  - 服务端**只推绑定/解绑事件，不推剪贴板内容** → 手机复制后必须由 Deck 主动拉取。
  - 控制套接字 `<state>/control.sock` 支持：`sync`、`status`（JSON，含 version/has_message）、`devices`（JSON）、`pair <CODE>`（阻塞直到对方确认）、`unbind <UIN>`。
  - `pair` 在守护进程运行时可用的；`code`（Deck 显示码）需要先停进程且需交互确认。
  - `Backend::detect()`：有 `WAYLAND_DISPLAY` + `wl-paste/wl-copy` → Wayland；否则 `DISPLAY` + `xclip` → X11。
  - 状态目录 `--state` / `WXCLIPD_STATE`，内含身份私钥，属敏感数据。

### 3.2 架构

```
微信输入法 App ⇄ wetype.weixin.qq.com ⇄ wxclipd(--poll-interval 90) ⇄ 系统剪贴板(wl-copy/xclip)
                                            │ control.sock
                                     xclip-deck Python 后端
                                     ├─ /api/wetype/*  (HTTP)
                                     ├─ QAM 面板 (React)
                                     └─ /wetype.html (手机浏览器)
```
- `wxclipd run` 由插件作为子进程托管（`start_new_session=True`），**不是** systemd 服务（避免与 SteamOS 更新/Decky 卸载纠缠）。
- 进程只由插件启停；Decky 只 SIGTERM 插件进程本身、不杀孙进程（已确认），所以必须有 PID 文件 + 单实例检测 + `_unload` 显式 kill。

### 3.3 目录与文件

| 用途 | 路径 |
|---|---|
| 二进制 | `DECKY_PLUGIN_DIR/bin/wxclipd`（CI 产出，755） |
| 身份/状态 | `DECKY_PLUGIN_RUNTIME_DIR/wxclipd/`（`identity.json`、`control.sock`、`*.lock`） |
| 运行日志 | `DECKY_PLUGIN_LOG_DIR/wxclipd.log`（单文件轮转，上限 1MB） |
| PID 文件 | `DECKY_PLUGIN_RUNTIME_DIR/wxclipd.pid` |

### 3.4 子进程托管（新模块 `py_modules/wetype_sync.py`）

```python
class WetypeDaemon:
    def build_env(self):
        env = {"HOME": DECKY_USER_HOME, "USER": DECKY_USER,
               "PATH": "/usr/local/bin:/usr/bin:/bin",
               "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}",
               "DBUS_SESSION_BUS_ADDRESS": f"unix:path=/run/user/{os.getuid()}/bus",
               "LD_LIBRARY_PATH": "", "LANG": "C.UTF-8"}
        backend = resolve_backend(plugin)          # auto | wayland | x11
        if backend == "wayland": env["WAYLAND_DISPLAY"] = detect_wayland_socket()
        else: env["DISPLAY"] = ":0"; env["XAUTHORITY"] = detect_xauthority()
        return env

    def start(self):
        # 0) 已有实例（外部/manual 启动）能通过控制套接字应答 → 直接采纳
        # 1) exe 存在且可执行，否则报 WETYPE_BIN_MISSING
        # 2) Popen([bin, "run", "--state", state, "--poll-interval", str(90),
        #          "--no-paste-trigger", "--name", name],
        #         env=..., cwd=runtime_dir, start_new_session=True,
        #         stdout=log_fp, stderr=STDOUT)
        # 3) 等 control.sock 可应答（≤ 8s），否则收集日志末尾报错
```
- `--no-paste-trigger`：不读 `/dev/input`（否则需要 udev 规则，且权限敏感）。
- `--interval 400`（本地剪贴板轮询）保持默认。
- 单实例：`flock` PID 文件 + `control.sock` 探测双保险。

### 3.5 控制面客户端

```python
def control(command: str, timeout: float = 5.0) -> str:  # unix socket，发一行收全文
    ...
def status() -> dict          # {"local":{uin,name},"paired":bool,"clipboard":{version,...}}
def devices() -> list         # 已绑定设备
def sync_now() -> None        # 触发立即拉取
def pair(code, timeout=150)   # 阻塞到手机确认；由后台线程调用
def unbind(uin) -> None
```
所有调用都在 `asyncio.to_thread` 中执行，绝不阻塞 server/main loop。

### 3.6 状态机与自愈

```
disabled ──enable──> starting ──ok──> running ──┬─> paired
   ^                    │                       └─> unpaired
   └────disable─────────┴──error(backoff)───────┘
```
- 守护线程每 20s：`enabled==True` 且进程不存活且控制套接字无应答 → 重启，退避 5/10/30/60/300s；连续失败 5 次置 `last_error`，UI 展示日志末尾。
- 进程退出码/日志尾部作为 `last_error` 返回（截断 500 字符）。
- 插件 `_unload` / `_uninstall`：SIGTERM → 5s → SIGKILL，并删除 PID 文件。

### 3.7 状态查询与缓存（避免把 90 秒轮询放大）

控制面的 `status` / `devices` 每次都是一次到微信服务器的往返。QAM 面板与网页每 3–5 秒轮询一次，
如果每次都透传，会把网络请求放大到每秒多次，既费电也容易被限流。因此：

- 后端维护本地缓存（`STATUS_CACHE_TTL = 90s`），`snapshot()` **只读缓存**，永不发起网络请求；
- 缓存刷新时机：守护进程启动成功、配对成功、解绑、手动同步（强制刷新），以及 watchdog 每 20s
  检查一次、仅在缓存过期（> 90s）时刷新一次；
- UI 仍是秒级刷新（读的是内存），而真实服务端请求量与 90s 的设计一致；
- 状态里附带 `cache_age_seconds`，设置页自检/日志可以判断数据新鲜度。

### 3.8 「立即同步」的语义与反馈

控制面的 `sync` 只是"叫醒循环"，不回传内容。实现：
```python
before = status()["clipboard"]["version"]
control("sync")
# 最多轮询 8s，version 变化 → changed=True
after  = status()
return {"status": "success", "changed": before != after["version"], "version": after}
```
UI 文案区分：`已拉取新内容` / `服务端暂无新内容` / `同步超时`。

### 3.9 90s 与"更快"的取舍

- 默认 `--poll-interval 90`（需求要求），可在设置页改为 30/60/90/180。
- 不做 `/dev/input` 粘贴触发（权限与隐私成本高），需要即时性时用「立即同步」。
- 轮询请求带版本号，服务端无变化时响应约 156 字节，功耗可忽略；deep-idle 逻辑不适用于守护进程（它不是 HTTP 服务）。

### 3.10 剪贴板后端

- `auto`：`wl-paste`+`wl-copy` 存在 → wayland；否则 `xclip` → x11；都没有 → 明确报错并提示"安装 xclip / wl-clipboard 或选择其它后端"。
- 显式 `wayland` / `x11` 覆盖，便于在 Deck 上实测切换。
- 自检接口返回：二进制是否存在、`wl-copy/wl-paste/xclip` 的绝对路径、最终选择的 backend、`DISPLAY`/`WAYLAND_DISPLAY`/`XDG_RUNTIME_DIR` 实际值、控制套接字是否可连。
- **不改**现有 `utils.set_clipboard_text`（用户确认该链路有效）；自检只做只读探测。

---

## 4. R3 设计：绑定 UI

### 4.1 后端 API 契约（HTTP + Decky RPC 共用同一实现）

| 方法 | 路径 / RPC | 入参 | 返回 |
|---|---|---|---|
| GET | `/api/wetype/status` · `get_wetype_status` | – | 见 4.2 |
| POST | `/api/wetype/enabled` · `set_wetype_enabled` | `{enabled:bool}` | `{status, enabled}` |
| POST | `/api/wetype/pair` · `wetype_pair` | `{code:"123456"}` | `{status:"pending"|"error", message}` |
| POST | `/api/wetype/sync` · `wetype_sync_now` | – | `{status, changed, version}` |
| POST | `/api/wetype/unbind` · `wetype_unbind` | `{uin:number}` | `{status}` |
| POST | `/api/wetype/settings` · `set_wetype_settings` | `{poll_interval?, backend?, name?}` | `{status, ...}` |
| GET | `/api/wetype/self-check` · `wetype_self_check` | – | 诊断字典 |
| GET | `/api/wetype/log` | `?lines=80` | `{status, lines:[...]}` |
| GET | `/wetype` | – | 302 → `/wetype.html` |

配对是**异步**的：`pair` 立即返回 `pending`，后台线程阻塞在控制套接字；UI 轮询 `status` 的 `pairing` 字段。

### 4.2 `status` 返回结构（稳定契约）

```json
{
  "status": "success",
  "available": true,                     // 二进制存在
  "enabled": true,                       // 用户开关
  "daemon": "running",                   // stopped|starting|running|error
  "paired": true,
  "devices": [{"uin": 123, "name": "iPhone", "platform": 2}],
  "local": {"uin": 456, "name": "Steam Deck"},
  "clipboard": {"has_message": true, "version": 42, "from_uin": 123, "expired": false},
  "pairing": {"state": "idle", "code": "", "started_at": 0, "peer": null, "error": ""},
  "last_sync_at": 1765000000,
  "last_error": "",
  "backend": "wayland (wl-clipboard)",
  "poll_interval": 90,
  "self_check": {"binary": "...", "wl_copy": "...", "xclip": "...", "warning": ""}
}
```

### 4.3 QAM（React，`src/index.tsx`）

- 主面板新增 `<PanelSection title="微信输入法">`（位置：服务区块之后）：
  - 状态行：`未启用 / 启动中 / 运行中·已配对(1 台) / 异常`
  - `ToggleField`：启用剪贴板同步
  - 未配对时：6 位 `TextField`（`inputMode=numeric`）+ `ButtonItem`「绑定」+ 提示"手机微信输入法 → 跨设备粘贴 → 显示配对码"
  - 配对中：`等待手机确认…` + 已过秒数
  - 已配对：设备列表（名称 + 解绑按钮）、`ButtonItem`「立即同步」、上次同步时间
  - `ButtonItem`「打开配对网页」→ `Router.Navigate` 到设置页的新 tab，同时展示 `http://<ip>:<port>/wetype.html`
- 设置页新增 tab「微信输入法」：轮询间隔下拉、剪贴板后端下拉、设备名、自检按钮（结果弹 `Modal`）、日志尾部。
- i18n：`src/i18n.ts` 同时补 `zh-CN` 与 `en-US`，键前缀 `wetype.*`。

### 4.4 远程浏览器 `/wetype.html`

- 独立静态页（纯 HTML+CSS+JS，无构建步骤），走现有静态文件服务（放进 `defaults/remote_web_ui/`）。
- 视觉沿用现有深色 Material 3 token（`#0d1116` 表面、`#2f3b4b` 描边、`border-radius 16px`、按钮 44px 高）。
- 内容：状态卡 → 配对码输入（6 位数字键盘，自动聚焦）→ 已绑定设备列表（解绑）→「立即同步」→ 上次同步/后端/版本。
- 页面可见时每 3s 轮询 `/api/wetype/status`（`document.visibilityState` 判断）；配对中 1s 轮询一次。
- 首次打开若未启用 → 显示引导与「启用」按钮（需要 Deck 侧已开启服务）。

### 4.5 远程 UI 入口注入

- 新增 `defaults/remote_web_ui/wetype_entry.js`，由 `_render_remote_web_index` 追加一个 `<script src="wetype_entry.js?v=<token>">`（三个分支都加）。
- 右下角悬浮圆钮（48px，微信绿 `#07C160`，`z-index:2147483000`），点击弹出居中 iframe 浮层（`/wetype.html?embed=1`，`max-width:560px`，带关闭按钮，ESC 可关）。
- 幂等：固定 DOM id、先删后建；`MutationObserver` 仅在元素被移除时重建。
- 不注入任何全局变量冲突；`embed=1` 时页面隐藏标题栏、缩小内边距。

### 4.6 路由改动清单

1. `html_templates.py`：新增 `handle_health`、`handle_wetype_page`（302）、`handle_wetype_api` 系列（或集中在一个 `handle_wetype_api(request, plugin, action)`）。
2. `_REMOTE_WEB_RESERVED_EXACT` 增加 `"wetype"`、`"wetype.html"`（防御性）。
3. `server_manager.py` `setup_main_server_routes`：在 catch-all 之前注册 `/api/health`、`/wetype`、`/api/wetype/*`。
4. 静态文件无需注册（`_resolve_remote_web_asset` 自动服务）。

---

## 5. 二进制交付与构建

本机（macOS，无 Docker、Zig 镜像不可达）无法交叉编译，采用 CI：

- 新增 `.github/workflows/wxclipd.yml`
  - `ubuntu-22.04`（glibc 更老，兼容性更好）+ `rustup target add x86_64-unknown-linux-musl` + `musl-tools` + `protobuf-compiler`
  - `git clone https://github.com/YuleBest/wetype-clipboard-sync-linux --depth 1` 并 **checkout 固定 commit**（`WXCLIPD_REF`，当前 `d6160d5`）
  - `cargo build --release --target x86_64-unknown-linux-musl -j 3`
  - `strip` + `sha256sum` → 上传 artifact；同时写 `bin/wxclipd.sha256`
- `build.yaml` / `release.yaml` 改为**校验并使用仓库内置的 `bin/wxclipd`**（sha256 校验），不再在 CI 重新构建：ubuntu-latest 构建出的二进制需要 glibc 2.39 + libssl.so.3，而仓库里的产物是 glibc 2.31 + 静态 OpenSSL，兼容更老的 SteamOS。
- 仓库保留 `wetype/VENDOR.md`（来源、commit、许可证、构建方式）。`bin/wxclipd` 已随仓库提交（x86_64 ELF，glibc ≤2.30，OpenSSL 静态链接），因此本地打包也能直接带上它。
- 本机（macOS，无 Docker）交叉编译已跑通：conda-forge 的 `zig` 做 C 编译器、`rust-std-x86_64-unknown-linux-gnu` 提供目标 std、`llvm-ar/ranlib` 归档、`protoc 29.3` 生成代码，脚本为 `tools/build_wxclipd_local.sh`，产物 glibc 基线 2.31。
- 许可证：`vendor/wx-ime-sdk` 为 Apache-2.0，需在仓库内附 `THIRD_PARTY.md` 与 LICENSE 副本；`wxclipd` 本体 MIT。

> 待用户执行：推送后跑一次 workflow，将 `bin/wxclipd` 提交；否则插件会在 UI 里明确提示"同步组件未安装"。

---

## 6. 兼容与降级

| 场景 | 行为 |
|---|---|
| 二进制缺失/不可执行 | `available=false`，UI 显示"同步组件未安装"，其余功能不受影响 |
| 未启用 | 守护进程不启动，UI 引导启用 |
| 剪贴板后端不可用 | 启动失败，`last_error` 给出缺失工具与三种后端的自检结果 |
| 未配对 | 状态 `unpaired`，UI 展示配对码输入 |
| 配对码错误/过期 | 控制面返回 `err 配对码必须是六位数字 / 配对超时` → 直接透传到 UI |
| 网络不可达 | 守护进程重连（上游内置），UI 显示守护进程日志尾部 |
| 同一状态目录已有实例 | 已存在实例能应答控制套接字 → 直接采纳，不重复启动 |
| 插件卸载 | `_uninstall` 停进程；运行数据在 `DECKY_PLUGIN_RUNTIME_DIR` 被 Decky 清理 |
| 服务端卡死（R1 回归） | watchdog ≤60s 自愈；失败时 UI 明确报错 |

---

## 7. 验证计划

### 7.1 本机（无需 Deck）

- `test/test_lifecycle.py`（新增，含假 `decky` 模块 stub）：
  1. 正常 start → `/api/health` 200 → stop → 端口释放；
  2. 注入"卡死 handler"（sleep 60）→ 服务仍在别的连接上响应 `/api/health`（验证 to_thread/超时）；
  3. 模拟僵尸监听（占端口但无响应）→ `start_server` 返回 error 而不是 success；
  4. force stop 后同端口可立即重新 start；
  5. `get_server_status` 连续调用不改变 switch 文件与句柄；
  6. 三次失败后 watchdog 触发一次 restart（用注入时钟/短间隔）。
- `test/test_wetype_control.py`：假控制套接字（`socket.socketpair`/UnixListener）验证 `status/devices/pair/sync/unbind` 解析与超时；假二进制脚本验证守护生命周期与 PID 文件。
- `pnpm run build` 必须零错误；`tsc --noEmit` 通过。
- `/wetype.html` 用 `python -m http.server` + 假 API 做一次手点（或 Playwright，如可用）。

### 7.2 Deck 上（用户执行，10 步）

```sh
# 0. 装插件后
ls -l ~/homebrew/plugins/xclip-deck/bin/wxclipd        # 期望 -rwxr-xr-x
command -v xclip wl-copy wl-paste                      # 记录哪些存在
# 1. QAM 打开「启用剪贴板同步」→ 状态变「运行中」
# 2. 手机微信输入法 → 跨设备粘贴 → 显示配对码
# 3. 手机浏览器打开 http://<deck-ip>:59271/wetype.html 输入配对码 → 绑壳
# 4. 手机复制一段文字 → 等 ≤90s → 在 Deck 的 X11 游戏/输入框 Ctrl+V
# 5. 点「立即同步」→ 5s 内应拿到内容
# 6. Deck 复制文本 → 手机微信输入法剪贴板应出现
# 7. 反复发 20 次文本传输 + 20 次同步 → `ss -ltnp | grep 59271` 仍在，页面不卡
# 8. 手动 `kill -STOP` 服务进程模拟卡死 → 观察 watchdog 60s 内恢复
# 9. 关插件再开 → 状态自恢复（不再需要重启 Deck）
# 10. 查看 ~/homebrew/data/xclip-deck/wxclipd 与日志目录
```

> 说明：Game Mode 下剪贴板只保证 X11/Xwayland 与 Proton 游戏互通；Steam UI（CEF）的剪贴板不受 `xclip` 影响（gamescope issue #916）。

---

## 8. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 非官方协议，官方改版失效 | 同步突然不可用 | 固定 commit + UI 显示协议错误；保留「文本传输」兜底 |
| 上游仓库/CI 不可用 | 无法构建二进制 | 仓库内保留已构建二进制 + sha256；必要时 vendor 源码 |
| Game Mode 剪贴板分层 | 粘不进某类游戏 | 明确说明 + 自检页给出后端诊断；X11/Proton 场景已验证 |
| 身份私钥泄露 | 账号维度风险 | 状态目录 0700，不出现在日志；UI 提示 |
| 轮询耗电 | 待机时唤醒 | 默认 90s；版本号去重，单次响应 ~156B |
| watchdog 与用户操作打架 | 关不掉 / 反复拉起 | 意图与事实分离；用户 stop 立即写 switch=0 并清 backoff |
| Decky 更新改动插件运行方式 | 子进程/权限变化 | 不依赖 root；显式 env；单实例探测 |

---

## 9. 实施顺序（里程碑）

1. **M1 生命周期修复**（`server_manager.py` + `html_templates.py` + `utils.py`）+ 单测 —— 可独立验收 R1。
2. **M2 `wetype_sync.py` + RPC/HTTP API + 自检**（无 UI 也能用 curl 验收）—— 验收 R2 后端。
3. **M3 QAM 面板 + 设置 tab + i18n**。
4. **M4 `/wetype.html` + 入口注入** —— 验收 R3。
5. **M5 CI 构建 + 文档 + README**。

每步结束跑：`python -m py_compile`、`pnpm run build`、新增单测。

---

## 10. 决策记录

| 项 | 决策 | 来源 |
|---|---|---|
| UI 范围 | 远程网页 + QAM 都做 | 用户选择 |
| 二进制交付 | GitHub Actions 构建并提交进仓库 | 用户选择 |
| 现有文本→剪贴板链路 | 不改语义，wetype 默认复用其后端探测思路 | 用户确认 |
| 配对方向 | 手机显示码 → Deck 输入（`pair CODE`）；Deck 出码（`code`）暂不做 | 源码限制 |
| 粘贴触发 | 关闭（`--no-paste-trigger`），用「立即同步」代替 | 权限/隐私 |
| 守护方式 | 插件托管子进程，不用 systemd | 生命周期可控 |

---

## 11. 实现落点（与本文档的对应关系）

| 设计项 | 落点 |
| --- | --- |
| 生命周期监督器 | `py_modules/server_lifecycle.py`（新）；`server_manager.py` 只保留委托与路由 |
| socket 所有权 | `start_server_thread()` finally 内 `runner.cleanup()`；`force_close_server_sockets()` 兜底 |
| 健康判定 | `GET /api/health`（`html_templates.handle_health`） |
| 只读状态 | `server_lifecycle.get_server_status()`（不写 switch / 不清句柄） |
| handler 非阻塞 | `_emit_decky` 加 2s 超时；`handle_text_upload` 的剪贴板/通知走 `to_thread` |
| WeType 守护 | `py_modules/wetype_sync.py`（新） |
| 控制面 | `<state>/control.sock`，纯 Python 客户端 |
| RPC / HTTP API | `main.py` 的 `get_wetype_status` 等；路由在 `setup_main_server_routes()` |
| QAM | `src/index.tsx` 的 `WetypePanel` / `WetypeSettingsTab`；i18n 在 `src/i18n.ts` |
| 远程页 | `defaults/remote_web_ui/wetype.html` + `wetype.js`；入口 `wetype_entry.js` |
| 二进制 | `.github/workflows/wxclipd.yml`、`tools/build_wxclipd.sh`、`wetype/VENDOR.md` |
| 回归测试 | `test/test_lifecycle.py`、`test/test_wetype_sync.py`、`test/test_web_routes.py` |

运行测试：

```sh
python3 -m unittest discover -s test -p 'test_[lw]*.py' -v
pnpm run build && npx tsc --noEmit
```
