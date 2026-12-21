# wetype_sync.py - WeType (微信输入法) cross-device clipboard sync
#
# Wraps the vendored `wxclipd` daemon from
#   https://github.com/YuleBest/wetype-clipboard-sync-linux  (MIT)
# whose protocol layer is https://github.com/mkdir700/wx-ime-sdk (Apache-2.0).
#
# Responsibilities
# ----------------
# * Own the daemon process lifetime (spawn as the plugin user, single instance,
#   explicit stop on unload, bounded auto-restart).
# * Talk to the daemon's control socket (status / devices / pair / sync / unbind)
#   instead of shelling out for every action.
# * Provide a JSON snapshot that both the QAM panel and the remote web UI use.
#
# Nothing in here blocks an event loop: callers wrap these functions in
# asyncio.to_thread() (see main.py / html_templates.py).

import asyncio
import glob
import json
import os
import shutil
import signal
import socket
import subprocess
import threading
import time

import decky

import config
import utils

# =============================================================================
# Constants
# =============================================================================

DEFAULT_POLL_INTERVAL = 90
MIN_POLL_INTERVAL = 15
MAX_POLL_INTERVAL = 600
DEFAULT_DEVICE_NAME = "Steam Deck"

CONTROL_TIMEOUT = 5.0
STATUS_TIMEOUT = 3.0
PAIR_TIMEOUT = 150.0
START_TIMEOUT = 12.0
STOP_TIMEOUT = 5.0
SYNC_WAIT_SECONDS = 8.0

CONTROL_SOCKET_NAME = "control.sock"
SHIM_NAME = "xclip"
SHIM_INBOX_NAME = "wetype-inbox.txt"
SHIM_OUTBOX_NAME = "wetype-outbox.txt"
INBOX_POLL_INTERVAL = 2.0

# The daemon answers `status` / `devices` with a round-trip to the WeType
# servers, so UI polling reads a local cache refreshed at most once per TTL.
STATUS_CACHE_TTL = 90.0
PID_FILE_NAME = "wxclipd.pid"
LOG_FILE_NAME = "wxclipd.log"
LOG_MAX_BYTES = 1024 * 1024

WATCHDOG_INTERVAL = 20.0
WATCHDOG_BACKOFF_SECONDS = (5.0, 10.0, 30.0, 60.0, 300.0)
WATCHDOG_MAX_ATTEMPTS = 5

VALID_BACKENDS = ("auto", "wayland", "x11")
VALID_PAIRING_STATES = ("idle", "pending", "success", "error")


class WetypeError(RuntimeError):
    """Raised for user-actionable WeType failures."""


# =============================================================================
# Path resolution
# =============================================================================

def plugin_root():
    root = getattr(decky, "DECKY_PLUGIN_DIR", None)
    if root:
        return str(root)
    return str(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def runtime_root(plugin=None):
    root = getattr(decky, "DECKY_PLUGIN_RUNTIME_DIR", None)
    if root:
        return str(root)
    return getattr(plugin, "data_dir", config.DATA_DIR)


def binary_path(plugin=None):
    override = str(getattr(plugin, "wetype_binary_path", "") or "").strip()
    if override:
        return override
    return os.path.join(plugin_root(), "bin", "wxclipd")


def state_dir(plugin=None):
    return os.path.join(runtime_root(plugin), "wxclipd")


def control_socket_path(plugin=None):
    return os.path.join(state_dir(plugin), CONTROL_SOCKET_NAME)


def pid_file_path(plugin=None):
    return os.path.join(runtime_root(plugin), PID_FILE_NAME)


def plugin_bin_dir():
    """Directory holding the bundled `wxclipd` and the `xclip` adapter."""
    return os.path.join(plugin_root(), "bin")


def inbox_path(plugin=None):
    """Where the bundled xclip adapter writes text captured from wxclipd."""
    return os.path.join(runtime_root(plugin), SHIM_INBOX_NAME)


def outbox_path(plugin=None):
    return os.path.join(runtime_root(plugin), SHIM_OUTBOX_NAME)


def shim_log_path(plugin=None):
    """Adapter invocation log, so the self check can prove wxclipd called it."""
    return os.path.join(runtime_root(plugin), "wetype-shim.log")


def log_file_path(plugin=None):
    log_dir = getattr(decky, "DECKY_PLUGIN_LOG_DIR", None) or "/tmp"
    try:
        os.makedirs(log_dir, exist_ok=True)
    except Exception:
        log_dir = "/tmp"
    return os.path.join(str(log_dir), LOG_FILE_NAME)


# =============================================================================
# Runtime state
# =============================================================================

def init_state(plugin):
    plugin.wetype_enabled = bool(getattr(plugin, "wetype_enabled", False))
    plugin.wetype_poll_interval = _clamp_interval(
        getattr(plugin, "wetype_poll_interval", DEFAULT_POLL_INTERVAL)
    )
    backend = str(getattr(plugin, "wetype_clipboard_backend", "auto") or "auto").strip().lower()
    plugin.wetype_clipboard_backend = backend if backend in VALID_BACKENDS else "auto"
    plugin.wetype_device_name = (
        str(getattr(plugin, "wetype_device_name", DEFAULT_DEVICE_NAME) or "").strip()
        or DEFAULT_DEVICE_NAME
    )
    plugin.wetype_binary_path = str(getattr(plugin, "wetype_binary_path", "") or "")

    plugin.wetype_proc = getattr(plugin, "wetype_proc", None)
    plugin.wetype_log_handle = getattr(plugin, "wetype_log_handle", None)
    plugin.wetype_started_at = float(getattr(plugin, "wetype_started_at", 0.0) or 0.0)
    plugin.wetype_last_sync_at = float(getattr(plugin, "wetype_last_sync_at", 0.0) or 0.0)
    plugin.wetype_last_version = int(getattr(plugin, "wetype_last_version", 0) or 0)
    plugin.wetype_last_inbox_mtime = float(
        getattr(plugin, "wetype_last_inbox_mtime", 0.0) or 0.0
    )
    plugin.wetype_last_delivered_text = str(
        getattr(plugin, "wetype_last_delivered_text", "") or ""
    )
    plugin.wetype_last_delivery_at = float(
        getattr(plugin, "wetype_last_delivery_at", 0.0) or 0.0
    )
    plugin.wetype_last_delivery_source = str(
        getattr(plugin, "wetype_last_delivery_source", "") or ""
    )
    plugin.wetype_last_delivery_chars = int(
        getattr(plugin, "wetype_last_delivery_chars", 0) or 0
    )
    plugin.wetype_last_paired = bool(getattr(plugin, "wetype_last_paired", False))
    plugin.wetype_last_devices = list(getattr(plugin, "wetype_last_devices", []) or [])
    plugin.wetype_last_local = dict(getattr(plugin, "wetype_last_local", {}) or {})
    plugin.wetype_last_error = str(getattr(plugin, "wetype_last_error", "") or "")
    cache = getattr(plugin, "wetype_cache", None)
    if not isinstance(cache, dict):
        plugin.wetype_cache = {"at": 0.0, "status": {}, "devices": [], "error": ""}
    plugin.wetype_cache = plugin.wetype_cache
    plugin.wetype_pairing = getattr(plugin, "wetype_pairing", None) or {
        "state": "idle",
        "code": "",
        "started_at": 0.0,
        "peer": None,
        "error": "",
    }
    plugin.wetype_restart_attempts = int(getattr(plugin, "wetype_restart_attempts", 0) or 0)
    plugin.wetype_next_retry = float(getattr(plugin, "wetype_next_retry", 0.0) or 0.0)
    plugin.wetype_watchdog_thread = getattr(plugin, "wetype_watchdog_thread", None)
    plugin.wetype_inbox_thread = getattr(plugin, "wetype_inbox_thread", None)
    plugin.wetype_stop_event = getattr(plugin, "wetype_stop_event", None)
    plugin.wetype_lock = getattr(plugin, "wetype_lock", None) or threading.RLock()


def _clamp_interval(value):
    try:
        interval = int(value)
    except Exception:
        interval = DEFAULT_POLL_INTERVAL
    return max(MIN_POLL_INTERVAL, min(MAX_POLL_INTERVAL, interval))


# =============================================================================
# Control socket client
# =============================================================================

def _control(plugin, command, timeout=CONTROL_TIMEOUT):
    """Send one command to the running daemon and return its raw reply."""
    path = control_socket_path(plugin)
    if not os.path.exists(path):
        raise WetypeError("同步服务未运行（找不到 control.sock）")

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(max(0.5, float(timeout)))
    try:
        sock.connect(path)
        sock.sendall(command.encode("utf-8"))
        try:
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        chunks = []
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                raise WetypeError(f"同步服务响应超时（{command}）")
            if not chunk:
                break
            chunks.append(chunk)
    except FileNotFoundError:
        raise WetypeError("同步服务未运行（control.sock 已消失）")
    except ConnectionRefusedError:
        raise WetypeError("同步服务未运行（control.sock 拒绝连接）")
    finally:
        try:
            sock.close()
        except Exception:
            pass

    reply = b"".join(chunks).decode("utf-8", "replace").strip()
    if reply.startswith("err"):
        message = reply[3:].strip() or "未知错误"
        raise WetypeError(message)
    return reply


def _control_json(plugin, command, timeout=STATUS_TIMEOUT):
    reply = _control(plugin, command, timeout)
    if not reply:
        raise WetypeError("同步服务返回了空响应")
    try:
        return json.loads(reply)
    except json.JSONDecodeError as parse_error:
        raise WetypeError(f"同步服务返回了无法解析的数据: {parse_error}")


def _cache(plugin):
    cache = getattr(plugin, "wetype_cache", None)
    if not isinstance(cache, dict):
        cache = {"at": 0.0, "status": {}, "devices": [], "error": ""}
        plugin.wetype_cache = cache
    return cache


def control_status(plugin, timeout=STATUS_TIMEOUT):
    return _control_json(plugin, "status", timeout)


def control_devices(plugin, timeout=STATUS_TIMEOUT):
    return _control_json(plugin, "devices", timeout)


def refresh_cache(plugin, force=True, ttl=STATUS_CACHE_TTL):
    """Refresh the local status/device cache (network; run outside the loop)."""
    cache = _cache(plugin)
    now = time.time()
    if not force and (now - float(cache.get("at") or 0.0)) < max(1.0, float(ttl)):
        return cache
    try:
        status_payload = control_status(plugin)
    except Exception as status_error:
        cache["at"] = now
        cache["error"] = str(status_error)
        return cache

    devices = []
    try:
        devices_payload = control_devices(plugin)
        devices = list(devices_payload.get("devices") or [])
        if not status_payload.get("local"):
            status_payload["local"] = devices_payload.get("local") or {}
    except Exception as device_error:
        config.logger.debug(f"WeType device list refresh failed: {device_error}")

    cache["at"] = now
    cache["status"] = status_payload
    cache["devices"] = devices
    cache["error"] = ""
    # Keep the last successful view so a daemon outage never looks like
    # "unpaired" (which would pop the pairing UI back up).
    plugin.wetype_last_paired = bool(status_payload.get("paired", False))
    plugin.wetype_last_devices = devices
    plugin.wetype_last_local = dict(status_payload.get("local") or {})
    return cache


def refresh(plugin):
    """Public alias used by RPC handlers after mutating operations."""
    return refresh_cache(plugin, force=True)


def control_sync(plugin):
    _control(plugin, "sync", 3.0)


def control_unbind(plugin, uin):
    try:
        target = int(uin)
    except Exception:
        raise WetypeError("设备 Uin 必须是数字")
    _control(plugin, f"unbind {target}", 10.0)


# =============================================================================
# Environment / backend detection
# =============================================================================

def _which(binary):
    search_path = "/usr/local/bin:/usr/bin:/bin"
    return shutil.which(binary, path=search_path)


def clipboard_tools():
    """Real system tools only (the bundled adapter is reported separately)."""
    shim = os.path.join(plugin_bin_dir(), SHIM_NAME)
    return {
        "wl_copy": _which("wl-copy"),
        "wl_paste": _which("wl-paste"),
        "xclip": _which("xclip"),
        "xsel": _which("xsel"),
        "qdbus": _which("qdbus"),
        "shim": shim if os.path.isfile(shim) else None,
    }


def _user_runtime_dir():
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return runtime_dir


def _detect_wayland_display():
    runtime_dir = _user_runtime_dir()
    try:
        candidates = sorted(glob.glob(os.path.join(runtime_dir, "wayland-*")))
        candidates = [item for item in candidates if not item.endswith(".lock")]
        if candidates:
            return os.path.basename(candidates[0])
    except Exception:
        pass
    return "wayland-0"


def _detect_xauthority():
    explicit = os.environ.get("XAUTHORITY")
    if explicit and os.path.exists(explicit):
        return explicit
    runtime_dir = _user_runtime_dir()
    candidates = [
        os.path.join(runtime_dir, "Xauthority"),
        os.path.join(runtime_dir, "gdm", "Xauthority"),
        os.path.join(runtime_dir, "gamescope", "Xauthority"),
        os.path.expanduser("~/.Xauthority"),
    ]
    for candidate in candidates:
        try:
            if os.path.exists(candidate):
                return candidate
        except Exception:
            continue
    return ""


def resolve_backend(plugin):
    """Return ``wayland``/``x11``/``""`` (unavailable) for the current host.

    ``x11`` also covers the bundled ``bin/xclip`` adapter: it forwards to a real
    xclip/xsel/Klipper/wl-clipboard, and otherwise hands the text to the plugin,
    which delivers it through the Steam client clipboard (the only copy path
    available on a stock SteamOS install).
    """
    preference = str(getattr(plugin, "wetype_clipboard_backend", "auto") or "auto").lower()
    tools = clipboard_tools()
    wayland_ready = bool(tools["wl_copy"] and tools["wl_paste"])
    x11_ready = bool(tools["xclip"] or tools["xsel"] or tools["qdbus"] or tools.get("shim"))

    if preference == "wayland":
        return "wayland" if wayland_ready else ""
    if preference == "x11":
        return "x11" if x11_ready else ""
    if wayland_ready:
        return "wayland"
    return "x11" if x11_ready else ""


def build_env(plugin):
    backend = resolve_backend(plugin)
    runtime_dir = _user_runtime_dir()
    env = {
        "HOME": getattr(decky, "DECKY_USER_HOME", None) or os.path.expanduser("~"),
        "USER": getattr(decky, "DECKY_USER", None) or os.environ.get("USER", "deck"),
        "PATH": os.pathsep.join(
            [plugin_bin_dir(), "/usr/local/bin", "/usr/bin", "/bin"]
        ),
        "XCLIPDECK_SHIM_INBOX": inbox_path(plugin),
        "XCLIPDECK_SHIM_OUTBOX": outbox_path(plugin),
        "XCLIPDECK_SHIM_LOG": shim_log_path(plugin),
        "XDG_RUNTIME_DIR": runtime_dir,
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime_dir}/bus",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "LD_LIBRARY_PATH": "",
        "WXCLIPD_STATE": state_dir(plugin),
    }
    env["DISPLAY"] = os.environ.get("DISPLAY") or ":0"
    authority = _detect_xauthority()
    if authority:
        env["XAUTHORITY"] = authority
    if backend == "wayland":
        env["WAYLAND_DISPLAY"] = _detect_wayland_display()
    else:
        # The bundled adapter may still fall back to wl-clipboard.
        wayland_display = _detect_wayland_display()
        if wayland_display and glob.glob(os.path.join(_user_runtime_dir(), wayland_display)):
            env["WAYLAND_DISPLAY"] = wayland_display
    return env


# =============================================================================
# Daemon lifecycle
# =============================================================================

def _proc_alive(plugin):
    proc = getattr(plugin, "wetype_proc", None)
    return bool(proc is not None and proc.poll() is None)


def daemon_responding(plugin, timeout=1.5):
    try:
        control_status(plugin, timeout)
        return True
    except Exception:
        return False


def is_running(plugin, timeout=1.5):
    if _proc_alive(plugin):
        return True
    # A daemon started outside the plugin (manual CLI) is usable too.
    return daemon_responding(plugin, timeout)


def _rotate_log(path):
    try:
        if os.path.exists(path) and os.path.getsize(path) > LOG_MAX_BYTES:
            backup = f"{path}.1"
            try:
                if os.path.exists(backup):
                    os.remove(backup)
                os.replace(path, backup)
            except Exception:
                open(path, "wb").close()
    except Exception:
        pass


def tail_log(plugin=None, lines=80):
    path = log_file_path(plugin)
    try:
        with open(path, "rb") as log_file:
            log_file.seek(0, os.SEEK_END)
            size = log_file.tell()
            block = 8192
            data = b""
            while size > 0 and data.count(b"\n") <= lines:
                step = min(block, size)
                size -= step
                log_file.seek(size)
                data = log_file.read(step) + data
        text = data.decode("utf-8", "replace")
        return [line for line in text.splitlines() if line.strip()][-lines:]
    except FileNotFoundError:
        return []
    except Exception as error:
        return [f"读取日志失败: {error}"]


def _write_pid_file(plugin, pid):
    try:
        path = pid_file_path(plugin)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as pid_file:
            pid_file.write(str(pid))
    except Exception as error:
        config.logger.debug(f"Failed to write wxclipd pid file: {error}")


def _remove_pid_file(plugin):
    try:
        os.remove(pid_file_path(plugin))
    except FileNotFoundError:
        pass
    except Exception as error:
        config.logger.debug(f"Failed to remove wxclipd pid file: {error}")


def _wait_for_control(plugin, timeout=START_TIMEOUT):
    deadline = time.time() + max(1.0, float(timeout))
    while time.time() < deadline:
        proc = getattr(plugin, "wetype_proc", None)
        if proc is not None and proc.poll() is not None:
            return False
        if daemon_responding(plugin, 1.0):
            return True
        time.sleep(0.25)
    return False


def start_daemon(plugin, reason="manual"):
    """Start the daemon if it is not already running. Blocking (call in thread)."""
    lock = plugin.wetype_lock
    with lock:
        if _proc_alive(plugin):
            return {"status": "success", "message": "同步服务已在运行", "daemon": "running"}

        if daemon_responding(plugin):
            config.logger.info("Adopting an already running wxclipd instance")
            return {"status": "success", "message": "同步服务已在运行", "daemon": "running"}

        binary = binary_path(plugin)
        if not os.path.isfile(binary):
            raise WetypeError(
                "同步组件未安装：缺少 bin/wxclipd（请运行构建 workflow 并把产物放进插件 bin/ 目录）"
            )
        if not os.access(binary, os.X_OK):
            raise WetypeError(f"同步组件不可执行：{binary}（chmod +x 后重试）")

        backend = resolve_backend(plugin)
        if not backend:
            raise WetypeError(
                "剪贴板后端设置为 wayland，但系统缺少 wl-clipboard（wl-copy/wl-paste）。"
                "请把设置里的剪贴板后端改回 auto 或 x11：x11 会通过插件自带的 xclip "
                "适配器转发到 xsel / Klipper，或直接把文本交给 Steam 客户端剪贴板。"
            )

        os.makedirs(state_dir(plugin), exist_ok=True)
        try:
            os.chmod(state_dir(plugin), 0o700)
        except Exception:
            pass

        # Drop text captured by a previous run so it is not replayed.
        try:
            os.remove(inbox_path(plugin))
        except OSError:
            pass
        plugin.wetype_last_inbox_mtime = 0.0
        plugin.wetype_last_delivered_text = ""

        log_path = log_file_path(plugin)
        _rotate_log(log_path)
        try:
            log_handle = open(log_path, "ab", buffering=0)
        except Exception as log_error:
            raise WetypeError(f"无法写入同步日志 {log_path}: {log_error}")

        command = [
            binary,
            "run",
            "--state",
            state_dir(plugin),
            "--poll-interval",
            str(_clamp_interval(getattr(plugin, "wetype_poll_interval", DEFAULT_POLL_INTERVAL))),
            "--no-paste-trigger",
            "--name",
            str(getattr(plugin, "wetype_device_name", DEFAULT_DEVICE_NAME) or DEFAULT_DEVICE_NAME),
        ]
        env = build_env(plugin)

        config.logger.info(
            "Starting wxclipd (reason=%s, backend=%s, state=%s)",
            reason,
            backend,
            state_dir(plugin),
        )
        try:
            proc = subprocess.Popen(
                command,
                env=env,
                cwd=runtime_root(plugin),
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        except Exception as spawn_error:
            try:
                log_handle.close()
            except Exception:
                pass
            raise WetypeError(f"启动同步服务失败: {spawn_error}")

        plugin.wetype_proc = proc
        plugin.wetype_log_handle = log_handle
        plugin.wetype_started_at = time.time()
        _write_pid_file(plugin, proc.pid)

        if not _wait_for_control(plugin, START_TIMEOUT):
            exit_code = proc.poll()
            tail = tail_log(plugin, 12)
            _terminate_proc(plugin, proc)
            plugin.wetype_last_error = "同步服务启动后未就绪"
            detail = "；".join(tail[-4:]) if tail else "无日志"
            raise WetypeError(
                f"同步服务启动失败（exit={exit_code}）：{detail}"
            )

        plugin.wetype_last_error = ""
        plugin.wetype_restart_attempts = 0
        plugin.wetype_next_retry = 0.0
        try:
            refresh_cache(plugin, force=True)
        except Exception as cache_error:
            config.logger.debug(f"WeType cache warm-up failed: {cache_error}")
        config.logger.info("wxclipd is ready (pid=%s)", proc.pid)
        return {"status": "success", "message": "同步服务已启动", "daemon": "running"}


def _terminate_proc(plugin, proc, timeout=STOP_TIMEOUT):
    if proc is None:
        return
    try:
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                proc.terminate()
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                config.logger.warning("wxclipd did not exit in time, sending SIGKILL")
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    proc.kill()
                try:
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
    except Exception as error:
        config.logger.warning(f"Failed to terminate wxclipd: {error}")
    finally:
        handle = getattr(plugin, "wetype_log_handle", None)
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
        plugin.wetype_log_handle = None
        plugin.wetype_proc = None
        plugin.wetype_started_at = 0.0
        _remove_pid_file(plugin)


def stop_daemon(plugin, reason="manual"):
    lock = plugin.wetype_lock
    with lock:
        proc = getattr(plugin, "wetype_proc", None)
        if proc is None:
            if daemon_responding(plugin, 1.0):
                config.logger.warning(
                    "wxclipd is running outside this plugin; leaving it untouched"
                )
                return {
                    "status": "success",
                    "message": "同步服务由外部启动，未由插件停止",
                }
            return {"status": "success", "message": "同步服务已停止"}
        config.logger.info("Stopping wxclipd (reason=%s)", reason)
        _terminate_proc(plugin, proc)
        return {"status": "success", "message": "同步服务已停止"}


# =============================================================================
# Text delivery (xclip adapter -> Steam client clipboard)
# =============================================================================

def _emit_event(plugin, event, payload):
    """Emit a decky event from a worker thread; returns True if delivered."""
    loop = getattr(plugin, "main_loop", None)
    if loop is None or not loop.is_running():
        return False

    async def _do():
        try:
            await decky.emit(event, payload)
            return True
        except Exception as error:
            config.logger.warning(f"WeType emit failed ({event}): {error}")
            return False

    try:
        future = asyncio.run_coroutine_threadsafe(_do(), loop)
        return bool(future.result(timeout=3.0))
    except Exception as error:
        config.logger.warning(f"WeType emit scheduling failed ({event}): {error}")
        return False


def _consume_inbox(plugin):
    """Return new text captured by the xclip adapter, or None."""
    path = inbox_path(plugin)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    if mtime <= float(getattr(plugin, "wetype_last_inbox_mtime", 0.0) or 0.0):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as inbox:
            text = inbox.read()
    except OSError:
        return None

    plugin.wetype_last_inbox_mtime = mtime
    if not text or text == getattr(plugin, "wetype_last_delivered_text", ""):
        return None
    plugin.wetype_last_delivered_text = text
    return text


def _deliver_text(plugin, text, source="poll"):
    """Persist the text and hand it to the QAM, which owns the Steam clipboard."""
    if not text:
        return False

    plugin.wetype_last_sync_at = time.time()
    plugin.wetype_last_delivery_at = plugin.wetype_last_sync_at
    plugin.wetype_last_delivery_source = source
    plugin.wetype_last_delivery_chars = len(text)
    try:
        os.makedirs(os.path.dirname(plugin.text_file_path), exist_ok=True)
        with open(plugin.text_file_path, "w", encoding="utf-8") as text_file:
            text_file.write(text)
    except Exception as error:
        config.logger.warning(f"Failed to persist WeType text: {error}")

    if source != "self-test" and hasattr(plugin, "studio"):
        plugin.studio.remember(text, "微信")
    emitted = _emit_event(plugin, "wetype_text", [text])
    if emitted:
        utils.queue_notification("微信输入法剪贴板", "已同步到 Steam 剪贴板")
    else:
        utils.queue_notification("微信输入法剪贴板", text[:120])

    config.logger.info(
        "WeType clipboard delivered (%s, %d chars, emitted=%s)",
        source,
        len(text),
        emitted,
    )
    return True


def _inbox_loop(plugin, stop_event):
    """Poll the adapter inbox while WeType sync is enabled."""
    while not stop_event.is_set():
        try:
            if bool(getattr(plugin, "wetype_enabled", False)):
                text = _consume_inbox(plugin)
                if text:
                    _deliver_text(plugin, text, "watch")
        except Exception as error:
            config.logger.debug(f"WeType inbox watcher error: {error}")
        if stop_event.wait(INBOX_POLL_INTERVAL):
            break


# =============================================================================
# Auto-restart watchdog
# =============================================================================

def _watchdog_loop(plugin, stop_event):
    config.logger.info("WeType watchdog started")
    while not stop_event.is_set():
        try:
            if bool(getattr(plugin, "wetype_enabled", False)):
                # Health comes from the process handle plus the cached control
                # status; probing the daemon every 20 s would add a round-trip
                # to the WeType servers on top of its own 90 s poll.
                cache = _cache(plugin)
                cache_age = time.time() - float(cache.get("at") or 0.0)
                if cache_age > STATUS_CACHE_TTL:
                    refresh_cache(plugin, force=False, ttl=STATUS_CACHE_TTL)
                    cache_age = time.time() - float(cache.get("at") or 0.0)
                cache_error = str(cache.get("error") or "")
                cache_ok = (
                    bool(cache.get("status"))
                    and not cache_error
                    and cache_age <= STATUS_CACHE_TTL * 2
                )
                daemon_up = _proc_alive(plugin)
                healthy = cache_ok or (daemon_up and not cache_error)
                if healthy:
                    if plugin.wetype_restart_attempts:
                        config.logger.info("WeType daemon is healthy again")
                    plugin.wetype_restart_attempts = 0
                    plugin.wetype_next_retry = 0.0
                    plugin.wetype_last_error = ""
                    if not _proc_alive(plugin):
                        config.logger.debug("Adopted an externally started wxclipd")
                else:
                    now = time.time()
                    if (
                        now >= float(getattr(plugin, "wetype_next_retry", 0.0) or 0.0)
                        and int(getattr(plugin, "wetype_restart_attempts", 0))
                        < WATCHDOG_MAX_ATTEMPTS
                    ):
                        attempts = int(getattr(plugin, "wetype_restart_attempts", 0)) + 1
                        plugin.wetype_restart_attempts = attempts
                        backoff = WATCHDOG_BACKOFF_SECONDS[
                            min(attempts - 1, len(WATCHDOG_BACKOFF_SECONDS) - 1)
                        ]
                        plugin.wetype_next_retry = now + backoff
                        config.logger.warning(
                            "WeType daemon down; restart attempt %s/%s in this cycle",
                            attempts,
                            WATCHDOG_MAX_ATTEMPTS,
                        )
                        try:
                            start_daemon(plugin, reason="watchdog")
                            plugin.wetype_restart_attempts = 0
                            plugin.wetype_next_retry = 0.0
                        except Exception as restart_error:
                            plugin.wetype_last_error = str(restart_error)
                            config.logger.error(
                                f"WeType restart failed: {restart_error}"
                            )
                    elif int(getattr(plugin, "wetype_restart_attempts", 0)) >= WATCHDOG_MAX_ATTEMPTS:
                        plugin.wetype_last_error = (
                            "同步服务多次启动失败，已停止自动重试（可点「重启服务」手动重试）"
                        )
        except Exception as loop_error:
            config.logger.error(f"WeType watchdog error: {loop_error}")

        if stop_event.wait(WATCHDOG_INTERVAL):
            break
    config.logger.info("WeType watchdog stopped")


def start_watchdog(plugin):
    if getattr(plugin, "wetype_watchdog_thread", None) is not None:
        return
    plugin.wetype_stop_event = threading.Event()
    plugin.wetype_watchdog_thread = threading.Thread(
        target=_watchdog_loop,
        args=(plugin, plugin.wetype_stop_event),
        name="xclip-deck-wetype-watchdog",
        daemon=True,
    )
    plugin.wetype_watchdog_thread.start()
    plugin.wetype_inbox_thread = threading.Thread(
        target=_inbox_loop,
        args=(plugin, plugin.wetype_stop_event),
        name="xclip-deck-wetype-inbox",
        daemon=True,
    )
    plugin.wetype_inbox_thread.start()


def stop_watchdog(plugin):
    stop_event = getattr(plugin, "wetype_stop_event", None)
    if stop_event is not None:
        stop_event.set()
    for name in ("wetype_watchdog_thread", "wetype_inbox_thread"):
        thread = getattr(plugin, name, None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        setattr(plugin, name, None)
    plugin.wetype_stop_event = None


# =============================================================================
# Pairing
# =============================================================================

def _pairing_busy(plugin):
    pairing = getattr(plugin, "wetype_pairing", {}) or {}
    if pairing.get("state") != "pending":
        return False
    started_at = float(pairing.get("started_at") or 0.0)
    return (time.time() - started_at) < PAIR_TIMEOUT


def pair(plugin, code):
    """Submit a 6-digit pairing code shown by the mobile WeType app."""
    normalized = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(normalized) != 6:
        raise WetypeError("配对码必须是 6 位数字")

    lock = plugin.wetype_lock
    with lock:
        if not is_running(plugin):
            if not bool(getattr(plugin, "wetype_enabled", False)):
                raise WetypeError("请先启用「微信输入法剪贴板同步」")
            start_daemon(plugin, reason="pair")
        if _pairing_busy(plugin):
            raise WetypeError("已有一次配对正在进行，请等待手机确认或稍后重试")

        plugin.wetype_pairing = {
            "state": "pending",
            "code": normalized,
            "started_at": time.time(),
            "peer": None,
            "error": "",
        }

    def _worker():
        try:
            reply = _control(plugin, f"pair {normalized}", PAIR_TIMEOUT)
            payload = json.loads(reply) if reply else {}
            peer = payload.get("peer") or None
            plugin.wetype_pairing = {
                "state": "success",
                "code": normalized,
                "started_at": time.time(),
                "peer": peer,
                "error": "",
            }
            plugin.wetype_last_error = ""
            plugin.wetype_restart_attempts = 0
            try:
                refresh_cache(plugin, force=True)
            except Exception:
                pass
            utils.queue_notification(
                "微信输入法已绑定",
                f"设备: {(peer or {}).get('name', '未知')}",
            )
            config.logger.info(f"WeType paired with {peer}")
        except Exception as pair_error:
            plugin.wetype_pairing = {
                "state": "error",
                "code": normalized,
                "started_at": time.time(),
                "peer": None,
                "error": str(pair_error),
            }
            config.logger.warning(f"WeType pairing failed: {pair_error}")

    thread = threading.Thread(
        target=_worker,
        name="xclip-deck-wetype-pair",
        daemon=True,
    )
    thread.start()
    return {
        "status": "pending",
        "message": "已提交配对码，请在手机上确认",
        "code": normalized,
    }


# =============================================================================
# Manual sync
# =============================================================================

def sync_now(plugin, wait_seconds=SYNC_WAIT_SECONDS):
    """Trigger an immediate pull and wait briefly for the version to change."""
    if not is_running(plugin):
        raise WetypeError("同步服务未运行，请先启用或在设置中点击「重启服务」")

    before_version = None
    try:
        before = control_status(plugin)
        before_version = (before.get("clipboard") or {}).get("version")
    except Exception as status_error:
        config.logger.debug(f"Pre-sync status failed: {status_error}")

    control_sync(plugin)

    deadline = time.time() + max(1.0, float(wait_seconds))
    after = None
    delivered = False
    while time.time() < deadline:
        time.sleep(0.4)
        text = _consume_inbox(plugin)
        if text:
            delivered = _deliver_text(plugin, text, "sync-now")
            break
        try:
            after = control_status(plugin)
        except Exception:
            continue
        version = (after.get("clipboard") or {}).get("version")
        if before_version is None or version != before_version:
            break

    if not delivered:
        text = _consume_inbox(plugin)
        if text:
            delivered = _deliver_text(plugin, text, "sync-now-late")

    if after is None:
        try:
            after = control_status(plugin)
        except Exception:
            after = {}

    clipboard = after.get("clipboard") or {}
    version = clipboard.get("version")
    changed = before_version is None or version != before_version

    plugin.wetype_last_sync_at = time.time()
    try:
        refresh_cache(plugin, force=True)
    except Exception:
        pass
    if version is not None:
        try:
            plugin.wetype_last_version = int(version)
        except Exception:
            pass

    return {
        "status": "success",
        "changed": bool(changed),
        "version": version,
        "has_message": bool(clipboard.get("has_message")),
        "from_uin": clipboard.get("from_uin"),
        "expired": bool(clipboard.get("expired")),
        "synced_at": plugin.wetype_last_sync_at,
        "copied": bool(delivered),
        "message": "已拉取新内容" if changed else "服务端暂无新内容",
    }


# =============================================================================
# Snapshot / diagnostics
# =============================================================================

def _normalize_pairing(plugin):
    pairing = dict(getattr(plugin, "wetype_pairing", {}) or {})
    if pairing.get("state") not in VALID_PAIRING_STATES:
        pairing["state"] = "idle"
    if pairing.get("state") == "pending" and not _pairing_busy(plugin):
        pairing = {
            "state": "error",
            "code": pairing.get("code", ""),
            "started_at": pairing.get("started_at", 0.0),
            "peer": None,
            "error": "配对等待超时，请重新在手机上生成配对码",
        }
        plugin.wetype_pairing = pairing
    if pairing.get("state") in ("success", "error") and _pairing_busy(plugin):
        # A new attempt started while an old result was pending.
        pass
    return pairing


def snapshot(plugin):
    """JSON-ready status used by both UIs. Never raises and never blocks.

    All daemon data comes from the local cache so a 3-5 s UI poll does not
    hammer the WeType servers; the cache itself is refreshed by the watchdog,
    by user actions, and on demand.
    """
    binary = binary_path(plugin)
    available = bool(os.path.isfile(binary) and os.access(binary, os.X_OK))
    enabled = bool(getattr(plugin, "wetype_enabled", False))
    backend = resolve_backend(plugin)
    proc_alive = _proc_alive(plugin)

    cache = _cache(plugin)
    cache_age = max(0.0, time.time() - float(cache.get("at") or 0.0))
    cached_status = cache.get("status") or {}
    cache_fresh = bool(cached_status) and cache_age <= STATUS_CACHE_TTL * 2

    local = dict(cached_status.get("local") or {}) or dict(
        getattr(plugin, "wetype_last_local", {}) or {}
    )
    clipboard = dict(cached_status.get("clipboard") or {})
    devices = list(cache.get("devices") or [])
    if not devices:
        devices = list(getattr(plugin, "wetype_last_devices", []) or [])
    if cached_status:
        paired = bool(cached_status.get("paired", False))
    else:
        paired = bool(getattr(plugin, "wetype_last_paired", False))
    status_error = str(cache.get("error") or "")

    if not available:
        daemon_state = "unavailable"
    elif proc_alive and cache_fresh:
        daemon_state = "running"
    elif proc_alive:
        daemon_state = "starting"
    elif enabled and cache_fresh:
        # A daemon we do not own (manual CLI start) can still be adopted.
        daemon_state = "running"
    elif enabled:
        daemon_state = "error"
    else:
        daemon_state = "stopped"

    error = str(getattr(plugin, "wetype_last_error", "") or "") or status_error
    if daemon_state == "error" and not error:
        error = "同步服务未运行"

    return {
        "status": "success",
        "available": available,
        "enabled": enabled,
        "daemon": daemon_state,
        "paired": bool(paired),
        "devices": devices,
        "local": local,
        "clipboard": clipboard,
        "pairing": _normalize_pairing(plugin),
        "last_sync_at": float(getattr(plugin, "wetype_last_sync_at", 0.0) or 0.0),
        "last_version": int(getattr(plugin, "wetype_last_version", 0) or 0),
        "last_error": error,
        "backend": backend,
        "backend_preference": str(getattr(plugin, "wetype_clipboard_backend", "auto")),
        "delivery": delivery_mode(plugin),
        "poll_interval": int(getattr(plugin, "wetype_poll_interval", DEFAULT_POLL_INTERVAL)),
        "device_name": str(getattr(plugin, "wetype_device_name", DEFAULT_DEVICE_NAME)),
        "binary_path": binary,
        "restart_attempts": int(getattr(plugin, "wetype_restart_attempts", 0) or 0),
        "cache_age_seconds": int(cache_age),
        "status_known": bool(cached_status),
        "stale": bool(cached_status) and not cache_fresh,
        "log_tail": tail_log(plugin, 6) if daemon_state == "error" else [],
    }


def tail_shim_log(plugin=None, lines=12):
    try:
        with open(shim_log_path(plugin), "rb") as log_file:
            log_file.seek(0, os.SEEK_END)
            size = log_file.tell()
            log_file.seek(max(0, size - 8192))
            data = log_file.read().decode("utf-8", "replace")
        return [line for line in data.splitlines() if line.strip()][-lines:]
    except OSError:
        return []


def test_delivery(plugin):
    """Emit a synthetic wetype_text event to verify the QAM copy path."""
    stamp = time.strftime("%H:%M:%S")
    text = f"XClip Deck 测试投递 {stamp}"
    delivered = _deliver_text(plugin, text, "self-test")
    return {
        "status": "success" if delivered else "error",
        "text": text,
        "emitted": bool(getattr(plugin, "wetype_last_delivery_source", "") == "self-test"),
        "message": "已发送测试文本，检查剪贴板是否更新" if delivered else "投递失败",
    }


def delivery_mode(plugin):
    """How text reaches the local clipboard (reported in the self check)."""
    tools = clipboard_tools()
    if tools["xclip"]:
        return "system-xclip"
    if tools["xsel"]:
        return "shim-xsel"
    if tools["qdbus"]:
        return "shim-klipper"
    if tools["wl_copy"] and tools["wl_paste"]:
        return "shim-wl-clipboard"
    return "steam-client"


def self_check(plugin):
    """Diagnostics for the 'self check' button in both UIs."""
    binary = binary_path(plugin)
    tools = clipboard_tools()
    backend = resolve_backend(plugin)
    state = state_dir(plugin)
    enabled = bool(getattr(plugin, "wetype_enabled", False))
    mode = delivery_mode(plugin)
    warnings = []
    notes = []

    exists = os.path.isfile(binary)
    executable = bool(exists and os.access(binary, os.X_OK))
    if not exists:
        warnings.append("未找到 bin/wxclipd，请使用发布包（见 bin/README.md）")
    elif not executable:
        warnings.append("bin/wxclipd 没有可执行权限（chmod +x）")
    if not tools.get("shim"):
        warnings.append("缺少 bin/xclip 适配器，无法把文本交给 Steam 客户端剪贴板")
    if backend == "":
        warnings.append("剪贴板后端设置不可用（wayland 缺少 wl-clipboard）")
    if not os.path.isdir(state):
        if enabled:
            warnings.append("身份目录尚未初始化，启用后会自动创建")
        else:
            notes.append("身份目录将在首次启用同步时创建")
    daemon_status = {}
    if is_running(plugin):
        try:
            daemon_status = control_status(plugin)
        except Exception as status_error:
            notes.append(f"读取服务端剪贴板状态失败：{status_error}")

    inbox = inbox_path(plugin)
    try:
        inbox_stat = os.stat(inbox)
        inbox_info = {
            "path": inbox,
            "exists": True,
            "mtime": inbox_stat.st_mtime,
            "size": inbox_stat.st_size,
        }
    except OSError:
        inbox_info = {"path": inbox, "exists": False, "mtime": 0.0, "size": 0}

    poller = getattr(plugin, "wetype_inbox_thread", None)
    if mode == "steam-client":
        notes.append(
            "系统没有剪贴板 CLI，已启用内置 xclip 适配器：拉取到的文本会通过 "
            "Steam 客户端剪贴板（QAM 接收事件）写入。"
        )

    return {
        "status": "success",
        "binary": {
            "path": binary,
            "exists": exists,
            "executable": executable,
            "size": os.path.getsize(binary) if exists else 0,
        },
        "tools": tools,
        "backend": backend,
        "backend_preference": str(getattr(plugin, "wetype_clipboard_backend", "auto")),
        "delivery": mode,
        "inbox": inbox_info,
        "poller_alive": bool(poller is not None and poller.is_alive()),
        "paired": bool(daemon_status.get("paired", False)),
        "clipboard": daemon_status.get("clipboard") or {},
        "last_delivery": {
            "at": float(getattr(plugin, "wetype_last_delivery_at", 0.0) or 0.0),
            "source": str(getattr(plugin, "wetype_last_delivery_source", "") or ""),
            "chars": int(getattr(plugin, "wetype_last_delivery_chars", 0) or 0),
        },
        "shim_log": tail_shim_log(plugin, 12),
        "env": build_env(plugin),
        "state_dir": state,
        "state_dir_exists": os.path.isdir(state),
        "control_socket": control_socket_path(plugin),
        "daemon_running": is_running(plugin),
        "warnings": warnings,
        "notes": notes,
    }


# =============================================================================
# Plugin lifecycle hooks
# =============================================================================

async def on_plugin_start(plugin):
    """Called from _main: start daemon + watchdog without blocking the loop."""
    if not bool(getattr(plugin, "wetype_enabled", False)):
        config.logger.info("WeType sync disabled; daemon not started")
        return

    def _boot():
        try:
            start_daemon(plugin, reason="plugin_start")
        except Exception as boot_error:
            plugin.wetype_last_error = str(boot_error)
            config.logger.error(f"WeType daemon did not start: {boot_error}")

    threading.Thread(target=_boot, name="xclip-deck-wetype-boot", daemon=True).start()
    start_watchdog(plugin)


async def on_plugin_stop(plugin):
    await asyncio.to_thread(stop_watchdog, plugin)
    try:
        await asyncio.to_thread(stop_daemon, plugin, reason="plugin_unload")
    except Exception as stop_error:
        config.logger.error(f"Failed to stop WeType daemon: {stop_error}")
