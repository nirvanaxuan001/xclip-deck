# server_manager.py - Server management functions for xclip-deck
#
# This module provides server lifecycle management including:
# - File manager server start/stop
# - Main HTTP server start/stop
# - Switch file monitoring
# - Server status management
# - Settings persistence

import os
import json
import threading
import asyncio
import time
import ipaddress
from aiohttp import web
import decky

# NOTE: Direct imports - Decky adds py_modules/ to sys.path
import config
import utils
import file_operations
import html_templates
import server_lifecycle

# =============================================================================
# Runtime Power Mode Helpers
# =============================================================================

_POWER_MODE_NORMAL = "normal"
_POWER_MODE_DEEP_IDLE = "deep_idle"
_LOOPBACK_HOSTS = {"localhost", "ip6-localhost", "127.0.0.1", "::1"}


def _normalize_power_mode(mode):
    raw = str(mode or "").strip().lower()
    if raw == _POWER_MODE_DEEP_IDLE:
        return _POWER_MODE_DEEP_IDLE
    return _POWER_MODE_NORMAL


def _ensure_power_state(plugin):
    now = time.time()

    plugin.server_power_mode = _normalize_power_mode(getattr(plugin, "server_power_mode", _POWER_MODE_NORMAL))

    try:
        last_activity = float(getattr(plugin, "last_external_activity_ts", 0.0) or 0.0)
    except Exception:
        last_activity = 0.0
    if last_activity <= 0 and bool(getattr(plugin, "server_running", False)):
        last_activity = now
    plugin.last_external_activity_ts = last_activity

    try:
        last_mode_change = float(getattr(plugin, "last_power_mode_change_ts", 0.0) or 0.0)
    except Exception:
        last_mode_change = 0.0
    if last_mode_change <= 0 and bool(getattr(plugin, "server_running", False)):
        last_mode_change = now
    plugin.last_power_mode_change_ts = last_mode_change


def _set_power_mode(plugin, mode, reason=""):
    _ensure_power_state(plugin)
    target_mode = _normalize_power_mode(mode)
    current_mode = _normalize_power_mode(getattr(plugin, "server_power_mode", _POWER_MODE_NORMAL))
    if target_mode == current_mode:
        return False

    plugin.server_power_mode = target_mode
    plugin.last_power_mode_change_ts = time.time()
    config.logger.info(
        "Power mode changed: %s -> %s (reason=%s)",
        current_mode,
        target_mode,
        reason or "unspecified",
    )
    return True


def _is_loopback_remote(remote):
    candidate = str(remote or "").strip().lower()
    if not candidate:
        return True
    if candidate in _LOOPBACK_HOSTS:
        return True

    if candidate.startswith("[") and "]" in candidate:
        candidate = candidate[1:candidate.find("]")]
    if "%" in candidate:
        candidate = candidate.split("%", 1)[0]

    if candidate.startswith("::ffff:"):
        mapped = candidate.split("::ffff:", 1)[1]
        try:
            return ipaddress.ip_address(mapped).is_loopback
        except Exception:
            pass

    try:
        return ipaddress.ip_address(candidate).is_loopback
    except Exception:
        return candidate.startswith("127.")


def _get_request_remote_address(request):
    remote = ""
    try:
        remote = str(request.remote or "").strip()
    except Exception:
        remote = ""
    if remote:
        return remote

    try:
        peername = request.transport.get_extra_info("peername")
        if isinstance(peername, (tuple, list)) and peername:
            return str(peername[0]).strip()
        if isinstance(peername, str):
            return peername.strip()
    except Exception:
        return ""
    return ""


def _has_active_critical_sessions(plugin, now=None):
    checker = getattr(html_templates, "has_active_transfer_or_terminal_sessions", None)
    if not callable(checker):
        return False, ""

    try:
        result = checker(plugin, now=now)
    except Exception as check_error:
        config.logger.warning(f"Failed to inspect active transfer/terminal sessions: {check_error}")
        return False, ""

    if isinstance(result, tuple):
        active = bool(result[0])
        reason = str(result[1]) if len(result) > 1 and result[1] is not None else ""
        return active, reason
    return bool(result), ""


def _evaluate_power_mode(plugin, source="periodic"):
    _ensure_power_state(plugin)

    if not bool(getattr(plugin, "server_running", False)):
        _set_power_mode(plugin, _POWER_MODE_NORMAL, f"{source}:server_not_running")
        plugin.last_external_activity_ts = 0.0
        return _POWER_MODE_NORMAL

    now = time.time()
    active_sessions, active_reason = _has_active_critical_sessions(plugin, now=now)
    if active_sessions:
        if _normalize_power_mode(getattr(plugin, "server_power_mode", _POWER_MODE_NORMAL)) == _POWER_MODE_DEEP_IDLE:
            _set_power_mode(plugin, _POWER_MODE_NORMAL, f"{source}:active_session:{active_reason or 'unknown'}")
        return _normalize_power_mode(getattr(plugin, "server_power_mode", _POWER_MODE_NORMAL))

    try:
        threshold_seconds = float(getattr(config, "DEEP_IDLE_IDLE_SECONDS", 300.0))
    except Exception:
        threshold_seconds = 300.0
    threshold_seconds = max(1.0, threshold_seconds)

    last_external = float(getattr(plugin, "last_external_activity_ts", 0.0) or 0.0)
    if last_external <= 0:
        plugin.last_external_activity_ts = now
        return _normalize_power_mode(getattr(plugin, "server_power_mode", _POWER_MODE_NORMAL))

    idle_seconds = max(0.0, now - last_external)
    mode = _normalize_power_mode(getattr(plugin, "server_power_mode", _POWER_MODE_NORMAL))
    if idle_seconds >= threshold_seconds and mode != _POWER_MODE_DEEP_IDLE:
        _set_power_mode(plugin, _POWER_MODE_DEEP_IDLE, f"{source}:idle_{int(idle_seconds)}s")
        return _POWER_MODE_DEEP_IDLE
    if idle_seconds < threshold_seconds and mode == _POWER_MODE_DEEP_IDLE:
        _set_power_mode(plugin, _POWER_MODE_NORMAL, f"{source}:activity_timer_reset")
        return _POWER_MODE_NORMAL
    return mode


def _get_switch_monitor_interval(plugin):
    _ensure_power_state(plugin)
    mode = _normalize_power_mode(getattr(plugin, "server_power_mode", _POWER_MODE_NORMAL))
    if mode == _POWER_MODE_DEEP_IDLE:
        return max(0.2, float(getattr(config, "SWITCH_MONITOR_CHECK_INTERVAL_DEEP_IDLE", 5.0)))
    return max(0.2, float(getattr(config, "SWITCH_MONITOR_CHECK_INTERVAL", 1.0)))


def _get_watchdog_interval(plugin):
    _ensure_power_state(plugin)
    mode = _normalize_power_mode(getattr(plugin, "server_power_mode", _POWER_MODE_NORMAL))
    if mode == _POWER_MODE_DEEP_IDLE:
        return max(0.5, float(getattr(config, "WATCHDOG_CHECK_INTERVAL_DEEP_IDLE", 30.0)))
    return max(0.5, float(getattr(config, "WATCHDOG_CHECK_INTERVAL", 10.0)))


def record_request_activity(plugin, request):
    if plugin is None or request is None:
        return False
    _ensure_power_state(plugin)
    if not bool(getattr(plugin, "server_running", False)):
        return False

    remote = _get_request_remote_address(request)
    # Requests to the Deck's own LAN IP must not count as phone activity.
    local = request.transport.get_extra_info("sockname") if getattr(request, "transport", None) else None
    if _is_loopback_remote(remote) or (isinstance(local, tuple) and local and remote == local[0]):
        return False

    now = time.time()
    plugin.last_external_activity_ts = now
    plugin.last_external_activity_remote = remote
    plugin.last_external_activity_path = str(getattr(request, "path", "") or "")
    plugin.last_external_activity_method = str(getattr(request, "method", "") or "")
    if _normalize_power_mode(getattr(plugin, "server_power_mode", _POWER_MODE_NORMAL)) == _POWER_MODE_DEEP_IDLE:
        _set_power_mode(
            plugin,
            _POWER_MODE_NORMAL,
            f"external_request:{plugin.last_external_activity_method} {plugin.last_external_activity_path}",
        )
    return True


# =============================================================================
# Switch File Monitoring
# =============================================================================

def _monitor_switch_file(plugin):
    """Monitor the switch file for changes with proper resource management
    
    Args:
        plugin: Plugin instance containing server state
    """
    # Create stop event for monitor thread
    plugin.monitor_stop_event = threading.Event()
    
    def monitor_thread_func():
        config.logger.info("Switch file monitor thread started")
        stop_event = plugin.monitor_stop_event
        last_modified = os.path.getmtime(plugin.switch_file_path) if os.path.exists(plugin.switch_file_path) else 0
        try:
            with open(plugin.switch_file_path, 'r') as switch_seed:
                last_value = switch_seed.read().strip()
        except Exception:
            last_value = ''
        _ensure_power_state(plugin)
        
        # Create a single event loop for this thread and reuse it
        monitor_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(monitor_loop)
        
        try:
            while not stop_event.is_set():
                try:
                    if os.path.exists(plugin.switch_file_path):
                        current_modified = os.path.getmtime(plugin.switch_file_path)
                        if current_modified != last_modified:
                            # Add debounce: wait a bit to avoid reacting to our own writes
                            if stop_event.wait(0.5):
                                break
                            
                            # Re-check if file was modified again (debounce)
                            new_modified = os.path.getmtime(plugin.switch_file_path)
                            if new_modified != current_modified:
                                # File is still being modified, skip this cycle
                                last_modified = new_modified
                                continue
                            
                            last_modified = current_modified
                            
                            # Read the new value
                            with open(plugin.switch_file_path, 'r') as f:
                                switch_value = f.read().strip()

                            if switch_value == last_value:
                                # Our own write (start/stop persist intent) must not
                                # re-trigger the monitor, otherwise it loops forever.
                                continue
                            last_value = switch_value
                            
                            config.logger.info(f"Switch file changed to: {switch_value}")
                            
                            # Use the monitor thread's event loop for async operations
                            if switch_value == '1':
                                plugin.server_desired = True
                                monitor_loop.run_until_complete(
                                    start_server(plugin, plugin.server_port)
                                )
                            elif switch_value == '0':
                                plugin.server_desired = False
                                monitor_loop.run_until_complete(stop_server(plugin))
                            
                except Exception as e:
                    config.logger.error(f"Error in switch file monitor: {e}")

                try:
                    _evaluate_power_mode(plugin, source="switch_monitor")
                except Exception as power_error:
                    config.logger.warning(f"Switch monitor power-mode evaluation failed: {power_error}")

                # Wait until next cycle or exit immediately when stop is requested.
                if stop_event.wait(_get_switch_monitor_interval(plugin)):
                    break
        finally:
            # Clean up the event loop properly
            try:
                # Cancel all pending tasks
                pending = asyncio.all_tasks(monitor_loop)
                for task in pending:
                    task.cancel()
                if pending:
                    monitor_loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception as e:
                config.logger.error(f"Error cleaning up monitor loop: {e}")
            finally:
                monitor_loop.close()
                config.logger.info("Switch file monitor thread stopped cleanly")
    
    # Start the monitor thread
    monitor_thread = threading.Thread(target=monitor_thread_func, daemon=True, name="switch_file_monitor")
    monitor_thread.start()


# =============================================================================
# Watchdog Health Monitor
# =============================================================================

def _watchdog_monitor(plugin):
    """Start the bounded self-healing watchdog (implementation in server_lifecycle)."""
    server_lifecycle.start_watchdog(plugin)


def stop_watchdog(plugin):
    """Stop the watchdog health monitor thread
    
    Args:
        plugin: Plugin instance containing server state
    """
    if hasattr(plugin, 'watchdog_stop_event') and plugin.watchdog_stop_event:
        config.logger.info("Stopping watchdog health monitor...")
        plugin.watchdog_stop_event.set()
        
        if hasattr(plugin, 'watchdog_thread') and plugin.watchdog_thread:
            plugin.watchdog_thread.join(timeout=2.0)
            if plugin.watchdog_thread.is_alive():
                config.logger.warning("Watchdog thread did not stop in time")
        
        plugin.watchdog_stop_event = None
        plugin.watchdog_thread = None
        config.logger.info("Watchdog health monitor stopped")


# Expose watchdog functions for external use
start_watchdog = _watchdog_monitor


# =============================================================================
# Main Server Management
# =============================================================================

async def start_server_async(plugin):
    """Create the app and bind the listening socket on the server loop."""
    return await server_lifecycle.start_server_async(plugin)


async def _wait_for_stop_event(stop_event):
    """Deprecated shim: kept for backwards compatibility."""
    return await server_lifecycle._wait_for_stop_event(stop_event)


def start_server_thread(plugin):
    """Run the HTTP server loop in its own thread (teardown owned by that loop)."""
    server_lifecycle.start_server_thread(plugin)


async def start_server(plugin, port=config.DEFAULT_SERVER_PORT):
    """Start the HTTP server (health-checked, idempotent, race-free)."""
    return await server_lifecycle.start_server(plugin, port)


async def stop_server(plugin):
    """Stop the HTTP server and report whether the port was really released."""
    return await server_lifecycle.stop_server(plugin)


async def get_server_status(plugin):
    """Read-only status snapshot (never mutates handles or the switch file)."""
    return await server_lifecycle.get_server_status(plugin)


# =============================================================================
# Settings Management
# =============================================================================

def _get_settings_store(plugin):
    """Resolve the preferred settings store exposed by Decky."""
    plugin_store = getattr(plugin, "settings", None)
    if plugin_store and hasattr(plugin_store, "getSetting") and hasattr(plugin_store, "setSetting"):
        return plugin_store, "plugin.settings"

    decky_store = getattr(decky, "settings", None)
    if decky_store and hasattr(decky_store, "getSetting") and hasattr(decky_store, "setSetting"):
        return decky_store, "decky.settings"

    return None, "none"


def _get_settings_backup_path(plugin):
    settings_dir = getattr(decky, "DECKY_PLUGIN_SETTINGS_DIR", None)
    if not settings_dir:
        settings_dir = getattr(plugin, "data_dir", config.DATA_DIR)
    return os.path.join(settings_dir, "settings.json")


def _load_settings_backup(plugin):
    path = _get_settings_backup_path(plugin)
    if not os.path.exists(path):
        return {}

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, dict):
        return data

    config.logger.warning(f"Ignoring invalid backup settings format at {path}")
    return {}


def _save_settings_backup(plugin, settings):
    path = _get_settings_backup_path(plugin)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp_path = f"{path}.tmp"
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=2)
    os.replace(temp_path, path)
    return path

async def load_settings(plugin):
    """Load server settings from Decky settings, with file backup fallback.
    
    Args:
        plugin: Plugin instance containing server state
    """
    try:
        settings = {}
        store, store_name = _get_settings_store(plugin)

        if store:
            try:
                value = store.getSetting(plugin.SETTINGS_KEY, {})
                if isinstance(value, dict):
                    settings = value
                elif value is not None:
                    config.logger.warning(f"Unexpected settings value type from {store_name}: {type(value)}")
            except Exception as e:
                config.logger.error(f"Failed to read settings from {store_name}: {e}")
        else:
            config.logger.warning("No Decky settings store available, trying backup file only")

        if not settings:
            try:
                settings = _load_settings_backup(plugin)
                if settings:
                    config.logger.info("Loaded settings from backup file")
                    if store:
                        try:
                            store.setSetting(plugin.SETTINGS_KEY, settings)
                            config.logger.info(f"Restored backup settings into {store_name}")
                        except Exception as restore_error:
                            config.logger.error(f"Failed to restore backup into {store_name}: {restore_error}")
            except Exception as backup_error:
                config.logger.error(f"Failed to load backup settings: {backup_error}")
                settings = {}
        
        # Load server running state
        plugin.server_running = bool(settings.get(plugin.SETTING_RUNNING, False))
        
        # Load server port
        try:
            plugin.server_port = int(settings.get(plugin.SETTING_PORT, config.DEFAULT_SERVER_PORT))
        except Exception:
            plugin.server_port = config.DEFAULT_SERVER_PORT

        # Load download directory
        downloads_dir = settings.get(plugin.SETTING_DOWNLOAD_DIR, config.DOWNLOADS_DIR)
        if isinstance(downloads_dir, str) and downloads_dir.strip():
            plugin.downloads_dir = downloads_dir
        else:
            plugin.downloads_dir = config.DOWNLOADS_DIR

        # Load auto copy text setting
        plugin.auto_copy_text_enabled = bool(settings.get(plugin.SETTING_AUTO_COPY_TEXT, False))
        plugin.prompt_upload_path_enabled = bool(settings.get(plugin.SETTING_PROMPT_UPLOAD_PATH, False))
        plugin.prevent_sleep_during_transfer_enabled = bool(
            settings.get(plugin.SETTING_PREVENT_SLEEP_DURING_TRANSFER, False)
        )
        plugin.language_preference = settings.get(plugin.SETTING_LANGUAGE, "auto")

        # WeType clipboard sync settings
        plugin.wetype_enabled = bool(settings.get(config.SETTING_WETYPE_ENABLED, False))
        try:
            plugin.wetype_poll_interval = int(
                settings.get(config.SETTING_WETYPE_POLL_INTERVAL, 90)
            )
        except Exception:
            plugin.wetype_poll_interval = 90
        plugin.wetype_clipboard_backend = str(
            settings.get(config.SETTING_WETYPE_BACKEND, "auto") or "auto"
        )
        plugin.wetype_device_name = str(
            settings.get(config.SETTING_WETYPE_DEVICE_NAME, "Steam Deck") or "Steam Deck"
        )

        # Ensure downloads directory exists
        try:
            os.makedirs(plugin.downloads_dir, exist_ok=True)
        except Exception as e:
            config.logger.error(f"Failed to create downloads directory: {e}")
        
        config.logger.info(
            "Loaded settings: running=%s, port=%s, downloads_dir=%s, auto_copy_text=%s, prompt_upload_path=%s, prevent_sleep_during_transfer=%s, language=%s",
            plugin.server_running,
            plugin.server_port,
            plugin.downloads_dir,
            plugin.auto_copy_text_enabled,
            plugin.prompt_upload_path_enabled,
            plugin.prevent_sleep_during_transfer_enabled,
            plugin.language_preference,
        )
        config.logger.info(
            "Loaded weType settings: enabled=%s, poll_interval=%s, backend=%s, device_name=%s",
            plugin.wetype_enabled,
            plugin.wetype_poll_interval,
            plugin.wetype_clipboard_backend,
            plugin.wetype_device_name,
        )
        _ensure_power_state(plugin)
        
    except Exception as e:
        config.logger.error(f"Failed to load settings: {e}")


async def save_settings(plugin):
    """Save server settings to Decky settings and backup file.
    
    Args:
        plugin: Plugin instance containing server state
    """
    settings = {
        plugin.SETTING_RUNNING: bool(plugin.server_running),
        plugin.SETTING_PORT: int(plugin.server_port),
        plugin.SETTING_DOWNLOAD_DIR: plugin.downloads_dir,
        plugin.SETTING_AUTO_COPY_TEXT: bool(plugin.auto_copy_text_enabled),
        plugin.SETTING_PROMPT_UPLOAD_PATH: bool(plugin.prompt_upload_path_enabled),
        plugin.SETTING_PREVENT_SLEEP_DURING_TRANSFER: bool(
            plugin.prevent_sleep_during_transfer_enabled
        ),
        plugin.SETTING_LANGUAGE: getattr(plugin, "language_preference", "auto"),
        config.SETTING_WETYPE_ENABLED: bool(getattr(plugin, "wetype_enabled", False)),
        config.SETTING_WETYPE_POLL_INTERVAL: int(
            getattr(plugin, "wetype_poll_interval", 90) or 90
        ),
        config.SETTING_WETYPE_BACKEND: str(
            getattr(plugin, "wetype_clipboard_backend", "auto") or "auto"
        ),
        config.SETTING_WETYPE_DEVICE_NAME: str(
            getattr(plugin, "wetype_device_name", "Steam Deck") or "Steam Deck"
        ),
    }

    persisted = False
    store_error = None
    store, store_name = _get_settings_store(plugin)
    if store:
        try:
            store.setSetting(plugin.SETTINGS_KEY, settings)
            persisted = True
        except Exception as e:
            store_error = f"{store_name} save failed: {e}"
    else:
        store_error = "Decky settings store unavailable"

    backup_path = None
    backup_error = None
    try:
        backup_path = _save_settings_backup(plugin, settings)
        persisted = True
    except Exception as e:
        backup_error = f"backup save failed: {e}"

    if not persisted:
        message = "; ".join([msg for msg in (store_error, backup_error) if msg]) or "unknown settings save failure"
        config.logger.error(f"Failed to save settings: {message}")
        raise RuntimeError(message)

    if store_error:
        config.logger.warning(store_error)
    if backup_error:
        config.logger.warning(backup_error)

    config.logger.info(
        f"Saved settings via {store_name} and backup file {backup_path}: {settings}"
    )


# =============================================================================
# CORS Middleware
# =============================================================================

@web.middleware
async def cors_middleware(request, handler):
    """Add CORS headers to allow requests from local HTML files (file:// protocol)"""
    plugin = request.app.get("plugin_state") if request.app is not None else None
    if plugin is not None:
        try:
            record_request_activity(plugin, request)
        except Exception as activity_error:
            config.logger.warning(f"Request activity tracking failed: {activity_error}")

    # Handle preflight OPTIONS requests
    if request.method == 'OPTIONS':
        response = web.Response()
    else:
        try:
            response = await handler(request)
        except web.HTTPException as ex:
            response = ex
    
    # Add CORS headers to all responses
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
    response.headers['Access-Control-Max-Age'] = '3600'
    
    return response


# =============================================================================
# Route Setup Helpers
# =============================================================================

def setup_main_server_routes(app, plugin):
    """Configure main server routes
    
    Args:
        app: aiohttp web.Application instance
        plugin: Plugin instance for accessing handlers
    """
    import studio
    import bridge_check
    app.router.add_post("/api/studio/bridge", bridge_check.handle)
    studio.routes(app, plugin)
    async def bridge_page(request):
        raise web.HTTPFound("/bridge.html")

    app.router.add_get("/bridge", bridge_page)
    # Main page / remote UI (served from packaged Flutter web bundle)
    app.router.add_get('/', lambda request: html_templates.handle_remote_web_index(request, plugin))
    app.router.add_get('/file-manager', lambda request: html_templates.handle_remote_web_file_manager_index(request, plugin))
    
    # Upload endpoints (need plugin for paths)
    app.router.add_post('/upload', lambda request: html_templates.handle_upload(request, plugin))
    app.router.add_post('/upload-chunk', lambda request: html_templates.handle_upload_chunk(request, plugin))
    app.router.add_post('/upload-status', lambda request: html_templates.handle_upload_status(request, plugin))
    app.router.add_post('/upload-text', lambda request: html_templates.handle_text_upload(request, plugin))
    app.router.add_get('/api/settings/upload-options', lambda request: html_templates.handle_upload_options(request, plugin))
    app.router.add_post('/api/debug/ingest-log', lambda request: html_templates.handle_debug_ingest_log(request, plugin))
    app.router.add_get('/api/debug/ingest-log', lambda request: html_templates.handle_debug_ingest_log(request, plugin))
    
    # File management routes
    app.router.add_post('/api/files/list', file_operations.get_file_list)
    app.router.add_post('/api/files/read', file_operations.read_file)
    app.router.add_post('/api/files/write', file_operations.write_file)
    app.router.add_post('/api/files/create', file_operations.create_file)
    app.router.add_post('/api/files/create-dir', file_operations.create_directory)
    app.router.add_post('/api/files/copy', file_operations.copy_file)
    app.router.add_post('/api/files/move', file_operations.move_file)
    app.router.add_post('/api/files/delete', file_operations.delete_file)
    app.router.add_get('/api/files/download', file_operations.download_file)
    app.router.add_post('/api/files/unpack', file_operations.unpack_archive)
    app.router.add_post('/api/files/add-to-steam', file_operations.add_file_to_steam)
    app.router.add_get('/api/system/sdcard', file_operations.get_sdcard_info)
    app.router.add_get('/api/system/overview', lambda request: html_templates.handle_system_overview(request, plugin))
    app.router.add_get('/api/system/game-art', lambda request: html_templates.handle_system_game_art(request, plugin))
    app.router.add_post('/api/system/control', lambda request: html_templates.handle_system_control(request, plugin))
    app.router.add_post('/api/system/exec', lambda request: html_templates.handle_terminal_exec(request, plugin))
    app.router.add_post('/api/system/terminal/start', lambda request: html_templates.handle_terminal_start(request, plugin))
    app.router.add_post('/api/system/terminal/poll', lambda request: html_templates.handle_terminal_poll(request, plugin))
    app.router.add_post('/api/system/terminal/input', lambda request: html_templates.handle_terminal_input(request, plugin))
    app.router.add_post('/api/system/terminal/stop', lambda request: html_templates.handle_terminal_stop(request, plugin))
    app.router.add_get('/api/media/list', file_operations.get_media_list)
    app.router.add_get('/api/media/preview', file_operations.get_media_preview)
    app.router.add_get('/api/health', lambda request: html_templates.handle_health(request, plugin))

    # WeType (微信输入法) clipboard sync: standalone page + JSON API.
    # Both are registered before the catch-all route below.
    app.router.add_get('/wetype', lambda request: html_templates.handle_wetype_page(request, plugin))
    app.router.add_get('/api/wetype/{action}', lambda request: html_templates.handle_wetype_api(request, plugin))
    app.router.add_post('/api/wetype/{action}', lambda request: html_templates.handle_wetype_api(request, plugin))
    app.router.add_get('/api/settings/language', lambda request: html_templates.handle_language_settings(request, plugin))

    # Flutter Web static assets + SPA fallback for non-API paths.
    app.router.add_get('/{path:.*}', lambda request: html_templates.handle_remote_web_static(request, plugin))
    
    # Add OPTIONS handler for CORS preflight
    app.router.add_route('OPTIONS', '/{path:.*}', lambda r: web.Response())


# =============================================================================
# Public API aliases
# =============================================================================

# Expose _monitor_switch_file as monitor_switch_file for external use
monitor_switch_file = _monitor_switch_file
