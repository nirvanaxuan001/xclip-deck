# server_lifecycle.py - HTTP server lifecycle supervision for xclip-deck
#
# Ownership model
# ---------------
# * The listening socket is created on the *server thread's* event loop and is
#   destroyed there too.  `runner.cleanup()` is therefore always executed on
#   that same loop, never from the plugin main loop.
# * Every start/stop/restart operation is serialised on the plugin main loop
#   behind a single asyncio.Lock.  Other threads/loops submit coroutines via
#   `run_on_main_loop()` instead of mutating server state directly.
# * Two different concepts are tracked:
#     - `server_desired` : what the user wants (mirrored into the switch file)
#     - `server_running` : whether /api/health actually answers over HTTP
#   A bound-but-unresponsive port therefore never counts as "running".
#
# This module intentionally keeps the legacy public names used by main.py:
#   start_server, stop_server, get_server_status, start_server_async,
#   start_server_thread, start_watchdog.

import asyncio
import http.client
import ipaddress
import json
import os
import re
import socket
import subprocess
import threading
import time

from aiohttp import web

import config
import utils

# =============================================================================
# Constants
# =============================================================================

HEALTH_ENDPOINT = "/api/health"
SERVER_THREAD_NAME = "xclip-deck-http-server"
WATCHDOG_THREAD_NAME = "xclip-deck-watchdog"

_PORT_PROBE_TIMEOUT = 0.4
_HEALTH_PROBE_TIMEOUT = 1.2
_STARTUP_HEALTH_TIMEOUT = 0.8
_STOP_GRACE_SECONDS = 5.0
_CLEANUP_TIMEOUT = 4.0
_PORT_RELEASE_TIMEOUT = 3.0

_WATCHDOG_BACKOFF_SECONDS = (15.0, 30.0, 60.0, 120.0, 300.0)
_WATCHDOG_MAX_ATTEMPTS = 5


def _server_manager():
    """Late import to avoid a circular import at module load time."""
    import server_manager

    return server_manager


# =============================================================================
# State initialisation
# =============================================================================

def init_lifecycle(plugin):
    """Initialise lifecycle state. Must be called from the plugin main loop."""
    from studio import Studio
    plugin.studio = Studio(plugin)
    plugin.main_loop = asyncio.get_running_loop()
    plugin._lifecycle_lock = asyncio.Lock()
    plugin.server_desired = bool(getattr(plugin, "server_desired", False))
    plugin.server_started_ts = float(getattr(plugin, "server_started_ts", 0.0) or 0.0)
    plugin.server_sockets = []
    plugin.server_generation = int(getattr(plugin, "server_generation", 0) or 0)
    plugin.last_error = str(getattr(plugin, "last_error", "") or "")
    plugin._wd_failures = 0
    plugin._wd_attempts = 0
    plugin._wd_next_retry = 0.0
    config.logger.info("Server lifecycle initialised (lock bound to main loop)")


def _get_lock(plugin):
    lock = getattr(plugin, "_lifecycle_lock", None)
    if lock is None:
        # Fallback for code paths that run before init_lifecycle().
        lock = asyncio.Lock()
        plugin._lifecycle_lock = lock
    return lock


async def run_on_main_loop(plugin, coro_factory):
    """Run ``coro_factory()`` on the plugin main loop from any thread/loop."""
    target = getattr(plugin, "main_loop", None)
    try:
        current = asyncio.get_running_loop()
    except RuntimeError:
        current = None

    if target is not None and target.is_running() and target is not current:
        future = asyncio.run_coroutine_threadsafe(coro_factory(), target)
        return await asyncio.wrap_future(future)
    return await coro_factory()


# =============================================================================
# Health probes
# =============================================================================

def _port_open_sync(port):
    return utils.is_port_in_use(port, timeout=_PORT_PROBE_TIMEOUT, retries=1)


def _healthy_sync(port, timeout=_HEALTH_PROBE_TIMEOUT):
    return utils.is_service_healthy(port, endpoint=HEALTH_ENDPOINT, timeout=timeout)


async def probe_service(plugin, port=None):
    """Return ``(port_open, healthy)`` without blocking the event loop."""
    port = int(port or getattr(plugin, "server_port", config.DEFAULT_SERVER_PORT))
    port_open = await asyncio.to_thread(_port_open_sync, port)
    healthy = False
    if port_open:
        healthy = await asyncio.to_thread(_healthy_sync, port)
    return port_open, healthy and _thread_alive(plugin) and _owns_listener(plugin)


def _thread_alive(plugin):
    thread = getattr(plugin, "server_thread", None)
    try:
        return bool(thread is not None and thread.is_alive())
    except Exception:
        return False


def _owns_listener(plugin):
    return bool(
        getattr(plugin, "server_sockets", None)
        or getattr(plugin, "runner", None) is not None
        or getattr(plugin, "site", None) is not None
    )


# =============================================================================
# Socket bookkeeping / forced release
# =============================================================================

def capture_server_sockets(plugin):
    """Remember the raw listening sockets so they can be closed out-of-band."""
    sockets = []
    try:
        server = getattr(getattr(plugin, "site", None), "_server", None)
        if server is not None:
            # `Server.sockets` returns read-only TransportSocket wrappers in
            # CPython 3.11+, so prefer the private raw socket list.
            raw = getattr(server, "_sockets", None)
            if raw is None:
                raw = getattr(server, "sockets", None)
            sockets = list(raw or [])
    except Exception as socket_error:
        config.logger.debug(f"Could not capture listening sockets: {socket_error}")
    plugin.server_sockets = sockets


def force_close_server_sockets(plugin):
    """Last-resort, OS-level close of the listening socket.

    ``socket.close()`` does not need the owning event loop, so this can be run
    from the supervisor thread when the server loop is wedged in a handler.
    """
    sockets = list(getattr(plugin, "server_sockets", None) or [])
    if not sockets:
        return 0
    closed = 0
    for sock in sockets:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            close = getattr(sock, "close", None)
            if callable(close):
                close()
            else:
                # TransportSocket wrapper: close the underlying fd directly.
                os.close(sock.fileno())
            closed += 1
        except Exception as close_error:
            config.logger.warning(f"Force close of listening socket failed: {close_error}")
    plugin.server_sockets = []
    config.logger.warning(f"Force-closed {closed} listening socket(s) on port {plugin.server_port}")
    return closed


def _wait_port_release_sync(port, timeout=_PORT_RELEASE_TIMEOUT):
    deadline = time.time() + max(0.2, float(timeout))
    while time.time() < deadline:
        if not _port_open_sync(port):
            return True
        time.sleep(0.1)
    return not _port_open_sync(port)


def find_port_owner_pid(port):
    """Best-effort lookup of the process owning ``port`` (Linux ``ss``)."""
    try:
        result = subprocess.run(
            ["ss", "-ltnp", f"sport = :{int(port)}"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
    except Exception:
        return None
    match = re.search(r"pid=(\d+)", result.stdout or "")
    if match:
        try:
            return int(match.group(1))
        except Exception:
            return None
    return None


# =============================================================================
# Server loop helpers (run on the server thread's loop)
# =============================================================================

async def _wait_for_stop_event(stop_event):
    """Block without polling until a stop event is set."""
    await asyncio.to_thread(stop_event.wait)


def _cancel_pending_tasks(loop):
    try:
        pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
    except Exception as cancel_error:
        config.logger.debug(f"Task cancellation during shutdown failed: {cancel_error}")


async def start_server_async(plugin):
    """Create the aiohttp app and bind the listening socket on the current loop."""
    generation = plugin.server_generation
    server_manager = _server_manager()

    app = web.Application(
        middlewares=[server_manager.cors_middleware],
        client_max_size=1024 ** 4,  # 1 TB limit for large file transfers
    )
    app["plugin_state"] = plugin
    server_manager.setup_main_server_routes(app, plugin)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, plugin.server_host, plugin.server_port)
    try:
        await site.start()
    except Exception:
        try:
            await runner.cleanup()
        except Exception:
            pass
        raise

    if generation != plugin.server_generation:
        await runner.cleanup()
        return None

    plugin.app = app
    plugin.runner = runner
    plugin.site = site
    capture_server_sockets(plugin)
    plugin.server_running = True
    plugin.server_started_ts = time.time()
    config.logger.info(f"HTTP server started on {plugin.server_host}:{plugin.server_port}")
    return runner


def start_server_thread(plugin):
    """Run the server loop in a dedicated thread and own its teardown."""
    generation = int(getattr(plugin, "server_generation", 0))
    stop_event = threading.Event()
    plugin.server_stop_event = stop_event

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    plugin.server_loop = loop

    runner = None
    try:
        runner = loop.run_until_complete(start_server_async(plugin))
        if not stop_event.is_set():
            loop.run_until_complete(_wait_for_stop_event(stop_event))
    except Exception as thread_error:
        config.logger.error(f"Server thread error: {thread_error}")
        if plugin.server_generation == generation:
            plugin.last_error = str(thread_error)
            plugin.server_running = False
    finally:
        # Critical ordering: close the listening socket *on this loop* before
        # closing the loop.  Otherwise the port stays bound forever.
        try:
            if runner is not None:
                loop.run_until_complete(
                    asyncio.wait_for(runner.cleanup(), _CLEANUP_TIMEOUT)
                )
        except Exception as cleanup_error:
            config.logger.warning(f"Server-loop cleanup failed: {cleanup_error}")
        finally:
            _cancel_pending_tasks(loop)
            try:
                loop.close()
            except Exception as loop_close_error:
                config.logger.debug(f"Loop close failed: {loop_close_error}")
            if int(getattr(plugin, "server_generation", 0)) == generation:
                plugin.server_sockets = []
                plugin.server_loop = None
                plugin.runner = None
                plugin.site = None
                plugin.app = None
                plugin.server_thread = None
            config.logger.info("Server thread stopped cleanly")


async def _wait_for_healthy(plugin, port, timeout):
    deadline = time.monotonic() + max(1.0, float(timeout))
    while time.monotonic() < deadline:
        if (await asyncio.to_thread(_healthy_sync, port, _STARTUP_HEALTH_TIMEOUT)
                and _thread_alive(plugin) and _owns_listener(plugin)):
            return True
        await asyncio.sleep(0.2)
    return False


def _describe_start_failure(plugin, port, port_open):
    pid = find_port_owner_pid(port)
    if pid:
        if pid == os.getpid():
            return f"端口 {port} 被当前进程内的残留监听占用（无 HTTP 响应），请重试"
        return f"端口 {port} 被其它进程占用 (pid {pid})"
    if port_open:
        return f"端口 {port} 已被占用（无法确定占用进程）"
    return f"服务器在超时时间内未就绪（端口 {port}）"


async def _start_unlocked(plugin, port):
    port = int(port or getattr(plugin, "server_port", config.DEFAULT_SERVER_PORT))
    plugin.server_port = port
    plugin.server_desired = True
    plugin.last_error = ""

    port_open, healthy = await probe_service(plugin, port)
    if healthy:
        config.logger.info(f"Server already healthy on port {port}, adopting it")
        plugin.server_running = True
        if not getattr(plugin, "server_started_ts", 0.0):
            plugin.server_started_ts = time.time()
        _write_switch(plugin, True)
        await _persist(plugin)
        ip_address = utils.get_ip_address()
        return {
            "status": "success",
            "message": "服务器已在运行",
            "ip_address": ip_address,
            "port": port,
            "url": f"http://{ip_address}:{port}",
        }

    if port_open and not healthy:
        # The port is bound but nothing answers.  If we own the listener this
        # is our zombie; recycle it.  Otherwise refuse loudly (no fake success).
        if _owns_listener(plugin) or _thread_alive(plugin):
            config.logger.warning(
                f"Port {port} is bound but unhealthy; recycling our own listener"
            )
            await _stop_unlocked(plugin, write_switch=False, force=True)
            port_open, healthy = await probe_service(plugin, port)
        if port_open and not healthy:
            owner = find_port_owner_pid(port)
            if owner == os.getpid():
                # Our own zombie survived the graceful path: hard close + retry.
                config.logger.warning(
                    f"Port {port} still held by this process (pid {owner}); forcing close"
                )
                await asyncio.to_thread(force_close_server_sockets, plugin)
                await asyncio.to_thread(_wait_port_release_sync, port, 1.5)
                port_open, healthy = await probe_service(plugin, port)
        if port_open and not healthy:
            message = _describe_start_failure(plugin, port, port_open)
            plugin.last_error = message
            plugin.server_running = False
            config.logger.error(f"Refusing to start server: {message}")
            return {"status": "error", "message": message}

    # Fresh start.
    plugin.server_generation = int(getattr(plugin, "server_generation", 0) or 0) + 1
    plugin.server_thread = threading.Thread(
        target=start_server_thread,
        args=(plugin,),
        name=SERVER_THREAD_NAME,
        daemon=True,
    )
    plugin.server_thread.start()
    config.logger.info(f"Server thread started (generation {plugin.server_generation})")

    if not await _wait_for_healthy(plugin, port, config.SERVER_STARTUP_TIMEOUT):
        port_open_now = await asyncio.to_thread(_port_open_sync, port)
        message = _describe_start_failure(plugin, port, port_open_now)
        plugin.last_error = message
        plugin.server_running = False
        config.logger.error(f"Server start failed: {message}")
        await _stop_unlocked(plugin, write_switch=False, force=True)
        # Keep the user's intent so the watchdog may retry.
        _write_switch(plugin, True)
        await _persist(plugin)
        return {"status": "error", "message": message}

    plugin.server_running = True
    plugin.server_started_ts = time.time()
    plugin.last_error = ""
    plugin.last_external_activity_ts = time.time()
    try:
        _server_manager()._set_power_mode(plugin, "normal", "start_server")
    except Exception:
        pass
    _write_switch(plugin, True)
    await _persist(plugin)

    ip_address = utils.get_ip_address()
    url = f"http://{ip_address}:{port}"
    config.logger.info(f"Server started successfully at {url}")
    return {
        "status": "success",
        "message": "服务器已启动",
        "ip_address": ip_address,
        "port": port,
        "url": url,
    }


async def start_server(plugin, port=None):
    """Public entry point - safe to call from any thread/loop."""

    async def _factory():
        async with _get_lock(plugin):
            return await _start_unlocked(plugin, port)

    return await run_on_main_loop(plugin, _factory)


# =============================================================================
# Stop
# =============================================================================

async def _stop_unlocked(plugin, write_switch=True, force=False):
    port = int(getattr(plugin, "server_port", config.DEFAULT_SERVER_PORT))
    if write_switch:
        # Only an explicit stop clears user intent; internal recycles
        # (start/restart paths) must keep the desired flag set.
        plugin.server_desired = False
        # Reflect the user's intent immediately so the watchdog does not
        # immediately resurrect the service.
        _write_switch(plugin, False)

    stop_event = getattr(plugin, "server_stop_event", None)
    if stop_event is not None:
        try:
            stop_event.set()
        except Exception:
            pass

    # The server thread alone cleans up its runner after the stop event.
    if force:
        try:
            await asyncio.to_thread(force_close_server_sockets, plugin)
        except Exception as force_error:
            config.logger.debug(f"Pre-emptive socket close failed: {force_error}")

    # 2) Wait for the thread to exit (join happens off the main loop).
    thread = getattr(plugin, "server_thread", None)
    if thread is not None and thread.is_alive():
        await asyncio.to_thread(thread.join, _STOP_GRACE_SECONDS)
        if thread.is_alive():
            config.logger.warning(
                "Server thread did not stop in time; forcing socket release"
            )
            await asyncio.to_thread(force_close_server_sockets, plugin)
            await asyncio.to_thread(thread.join, 2.0)

    # 3) Trust the port, not the flags.
    released = await asyncio.to_thread(_wait_port_release_sync, port, _PORT_RELEASE_TIMEOUT)
    plugin.server_running = False
    plugin.server_started_ts = 0.0
    plugin.last_external_activity_ts = 0.0
    try:
        _server_manager()._set_power_mode(plugin, "normal", "stop_server")
    except Exception:
        pass

    if released:
        # Invalidate a stalled thread before detaching its handles.
        if _thread_alive(plugin):
            plugin.server_generation += 1
        plugin.server_thread = None
        plugin.server_stop_event = None
        plugin.server_loop = None
        plugin.runner = None
        plugin.site = None
        plugin.app = None
        plugin.server_sockets = []
        plugin.last_error = ""
        config.logger.info("Server stopped successfully")
    else:
        plugin.last_error = f"停止后端口 {port} 仍被占用"
        config.logger.error(plugin.last_error)

    if write_switch:
        await _persist(plugin)

    return {
        "status": "success" if released else "error",
        "message": "服务器已停止" if released else plugin.last_error,
        "port_released": released,
    }


async def stop_server(plugin):
    """Public entry point - safe to call from any thread/loop."""

    async def _factory():
        async with _get_lock(plugin):
            return await _stop_unlocked(plugin, write_switch=True)

    return await run_on_main_loop(plugin, _factory)


# =============================================================================
# Restart
# =============================================================================

async def change_port(plugin, port):
    """Serialize the port switch with manual and watchdog restarts."""
    async def _factory():
        async with _get_lock(plugin):
            previous = plugin.server_port
            if port == previous:
                await _persist(plugin)
                return {"status": "success", "port": port}
            if await asyncio.to_thread(_port_open_sync, port):
                return {"status": "error", "message": "端口已被占用"}
            if plugin.server_running or _thread_alive(plugin):
                stopped = await _stop_unlocked(plugin, write_switch=False)
                if stopped["status"] != "success":
                    return stopped
                result = await _start_unlocked(plugin, port)
                if result["status"] != "success":
                    # The port may have been taken between probe and bind.
                    restored = await _start_unlocked(plugin, previous)
                    if restored["status"] != "success":
                        result["message"] += "；原端口恢复失败：" + restored["message"]
                    return result
            else:
                plugin.server_port = port
                await _persist(plugin)
            return {"status": "success", "port": port}

    return await run_on_main_loop(plugin, _factory)


async def restart_server(plugin, port=None, *, watchdog_event=None):
    """Force stop (if needed) and start again, serialised on the main loop."""

    async def _factory():
        async with _get_lock(plugin):
            if watchdog_event is not None and (
                watchdog_event.is_set() or not plugin.server_desired
                or port != plugin.server_port
                or (await probe_service(plugin, port))[1]
            ):
                return {"status": "skipped"}
            await _stop_unlocked(plugin, write_switch=False, force=True)
            if watchdog_event is not None and (watchdog_event.is_set() or not plugin.server_desired):
                return {"status": "skipped"}
            return await _start_unlocked(plugin, port or plugin.server_port)

    return await run_on_main_loop(plugin, _factory)


# =============================================================================
# Status (read-only)
# =============================================================================

def _lan_health(ip, port):
    # Bind the source to the very address we test. Do not follow redirects or
    # send a request to a stale address that now belongs to another device.
    address = ipaddress.IPv4Address(ip)
    if address.is_loopback or address.is_unspecified or address.is_multicast:
        return False
    conn = http.client.HTTPConnection(ip, port, timeout=2, source_address=(ip, 0))
    try:
        conn.request("GET", HEALTH_ENDPOINT)
        response = conn.getresponse()
        data = json.loads(response.read(4096))
        return (response.status == 200 and isinstance(data, dict)
                and data.get("plugin") == "xclip-deck" and data.get("status") == "ok"
                and data.get("pid") == os.getpid())
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        conn.close()


async def check_lan(plugin):
    port = plugin.server_port
    generation = plugin.server_generation
    _, healthy = await probe_service(plugin, port)
    if not healthy:
        return {"message": "本机健康检查失败，请检查文件服务是否启动"}
    ip = await asyncio.to_thread(utils.get_ip_address, force_refresh=True)
    passed = await asyncio.to_thread(_lan_health, ip, port)
    if generation != plugin.server_generation or port != plugin.server_port or not plugin.server_running:
        return {"message": "服务状态已变化，请重新检查"}
    if passed:
        return {"message": f"Deck 自测通过 · {ip}:{port}。手机可达性请用手机扫码验证。"}
    return {"message": f"本机服务正常，局域网地址 {ip}:{port} 自测失败，请核对网络和端口。"}


async def get_server_status(plugin):
    """Return a read-only snapshot. Never mutates switch file or handles."""
    port = int(getattr(plugin, "server_port", config.DEFAULT_SERVER_PORT))
    port_open, healthy = await probe_service(plugin, port)
    thread_alive = _thread_alive(plugin)

    # Converge the in-memory fact only; persistence and handle cleanup belong
    # to start/stop, never to a status read.
    plugin.server_running = bool(healthy)
    if healthy and not getattr(plugin, "server_started_ts", 0.0):
        plugin.server_started_ts = time.time()
    if not healthy:
        plugin.server_started_ts = 0.0

    desired = bool(getattr(plugin, "server_desired", False))
    last_error = str(getattr(plugin, "last_error", "") or "")
    if healthy:
        last_error = ""
        plugin.last_error = ""

    last_external_activity_ts = float(
        getattr(plugin, "last_external_activity_ts", 0.0) or 0.0
    )
    if last_external_activity_ts > 0:
        external_idle_seconds = max(0, int(time.time() - last_external_activity_ts))
    else:
        external_idle_seconds = 0

    return {
        "running": bool(healthy),
        "healthy": bool(healthy),
        "desired": desired,
        "port_in_use": bool(port_open),
        "thread_alive": thread_alive,
        "port": port,
        "host": plugin.server_host,
        "ip_address": utils.get_ip_address(),
        "power_mode": _server_manager()._normalize_power_mode(
            getattr(plugin, "server_power_mode", "normal")
        ),
        "external_idle_seconds": external_idle_seconds,
        "last_external_activity_ts": last_external_activity_ts,
        "deep_idle_threshold_seconds": int(
            float(getattr(config, "DEEP_IDLE_IDLE_SECONDS", 300.0))
        ),
        "last_error": last_error,
        "started_at": float(getattr(plugin, "server_started_ts", 0.0) or 0.0),
    }


# =============================================================================
# Switch-file intent helper
# =============================================================================

def _write_switch(plugin, desired):
    payload = "1" if desired else "0"
    try:
        # Avoid pointless writes: the switch-file monitor watches mtime, so a
        # rewrite of identical content would look like a user action.
        try:
            with open(plugin.switch_file_path, "r") as switch_file:
                if switch_file.read().strip() == payload:
                    return
        except FileNotFoundError:
            pass
        with open(plugin.switch_file_path, "w") as switch_file:
            switch_file.write(payload)
        config.logger.info("Switch file updated to %s", payload)
    except Exception as switch_error:
        config.logger.error(f"Failed to update switch file: {switch_error}")


async def _persist(plugin):
    try:
        await _server_manager().save_settings(plugin)
    except Exception as persist_error:
        config.logger.warning(f"Failed to persist server settings: {persist_error}")


# =============================================================================
# Watchdog (bounded self-healing)
# =============================================================================

def start_watchdog(plugin):
    plugin.watchdog_stop_event = threading.Event()
    stop_event = plugin.watchdog_stop_event
    plugin._wd_failures = 0
    plugin._wd_attempts = 0
    plugin._wd_next_retry = 0.0

    def _loop():
        config.logger.info("Watchdog health monitor thread started")
        watchdog_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(watchdog_loop)
        try:
            while not stop_event.is_set():
                try:
                    desired = bool(getattr(plugin, "server_desired", False))
                    port = int(getattr(plugin, "server_port", config.DEFAULT_SERVER_PORT))
                    port_open = _port_open_sync(port)
                    healthy = _healthy_sync(port) if port_open else False

                    if stop_event.is_set():
                        break
                    if desired != plugin.server_desired or port != plugin.server_port:
                        continue
                    if healthy and _thread_alive(plugin) and _owns_listener(plugin):
                        if plugin._wd_failures or plugin._wd_attempts:
                            config.logger.info(
                                "Watchdog: service healthy again, resetting counters"
                            )
                        plugin._wd_failures = 0
                        plugin._wd_attempts = 0
                        plugin._wd_next_retry = 0.0
                        plugin.server_running = desired
                        plugin.last_error = ""
                    elif desired:
                        plugin._wd_failures += 1
                        now = time.time()
                        if (
                            plugin._wd_failures >= 2
                            and now >= plugin._wd_next_retry
                            and plugin._wd_attempts < _WATCHDOG_MAX_ATTEMPTS
                        ):
                            plugin._wd_attempts += 1
                            backoff = _WATCHDOG_BACKOFF_SECONDS[
                                min(plugin._wd_attempts - 1, len(_WATCHDOG_BACKOFF_SECONDS) - 1)
                            ]
                            plugin._wd_next_retry = now + backoff
                            config.logger.warning(
                                "Watchdog: port %s unhealthy (failures=%s); restart attempt %s/%s",
                                port,
                                plugin._wd_failures,
                                plugin._wd_attempts,
                                _WATCHDOG_MAX_ATTEMPTS,
                            )
                            try:
                                result = watchdog_loop.run_until_complete(
                                    restart_server(plugin, port, watchdog_event=stop_event)
                                )
                                if result.get("status") == "success":
                                    plugin._wd_attempts = 0
                                    plugin._wd_failures = 0
                                    plugin._wd_next_retry = 0.0
                                    config.logger.info("Watchdog: restart succeeded")
                                elif result.get("status") != "skipped":
                                    plugin.last_error = result.get("message", "重启失败")
                                    config.logger.error(
                                        f"Watchdog: restart failed: {plugin.last_error}"
                                    )
                            except Exception as restart_error:
                                plugin.last_error = str(restart_error)
                                config.logger.error(
                                    f"Watchdog: restart raised: {restart_error}"
                                )
                        elif plugin._wd_attempts >= _WATCHDOG_MAX_ATTEMPTS:
                            plugin.last_error = (
                                f"服务多次未能恢复，已停止自动重试（端口 {port}）"
                            )
                    else:
                        plugin.server_running = False

                    try:
                        _server_manager()._evaluate_power_mode(plugin, source="watchdog")
                    except Exception as power_error:
                        config.logger.debug(f"Watchdog power-mode evaluation failed: {power_error}")
                except Exception as loop_error:
                    config.logger.error(f"Watchdog: unexpected error: {loop_error}")

                if stop_event.wait(_server_manager()._get_watchdog_interval(plugin)):
                    break
        finally:
            _cancel_pending_tasks(watchdog_loop)
            try:
                watchdog_loop.close()
            except Exception:
                pass
            config.logger.info("Watchdog health monitor thread stopped cleanly")

    plugin.watchdog_thread = threading.Thread(
        target=_loop,
        name=WATCHDOG_THREAD_NAME,
        daemon=True,
    )
    plugin.watchdog_thread.start()
