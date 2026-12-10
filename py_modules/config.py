# config.py - Configuration constants and logger setup for xclip-deck
#
# This module provides centralized configuration management including:
# - Logger setup (similar to ToMoon style)
# - Path constants
# - Server configuration constants
# - Settings keys

import os
import logging
from pathlib import Path

# =============================================================================
# Logger Setup
# =============================================================================

def setup_logger():
    """Setup and configure the logger for xclip-deck"""
    try:
        logging.basicConfig(
            level=logging.INFO,
            filename="/tmp/xclip-deck.log",
            format="[%(asctime)s | %(filename)s:%(lineno)s:%(funcName)s] %(levelname)s: %(message)s",
            filemode="a",
            force=True,
        )
    except Exception:
        # If file logging fails, fall back to console logging
        logging.basicConfig(
            level=logging.INFO,
            format="[%(asctime)s | %(filename)s:%(lineno)s:%(funcName)s] %(levelname)s: %(message)s",
            force=True,
        )
    return logging.getLogger("xclip-deck")

# Global logger instance
logger = setup_logger()
logger.setLevel(logging.INFO)

# =============================================================================
# Path Constants
# =============================================================================

# User home directory
HOME_DIR = str(Path.home())

# Downloads directory
DOWNLOADS_DIR = str(Path.home() / "Downloads")

# Data directory
SHARE_DIR = str(Path.home() / ".local" / "share")
DATA_DIR = os.path.join(SHARE_DIR, "xclip-deck")

# Text file path (for text transfer feature)
TEXT_FILE_PATH = os.path.join(DATA_DIR, "xclip-deck-text.txt")

# Switch file path (for service control)
SWITCH_FILE_PATH = os.path.join(DATA_DIR, "xclip-deck-switch.txt")

# Toast queue file path (for background notifications)
NOTIFICATION_QUEUE_PATH = os.path.join(DATA_DIR, "notification_queue.json")

# =============================================================================
# Server Configuration
# =============================================================================

# Default server host (bind to all interfaces)
DEFAULT_SERVER_HOST = "0.0.0.0"

# Main server port
DEFAULT_SERVER_PORT = 59271

# =============================================================================
# Timeout Configuration
# =============================================================================

# Server startup timeout (seconds) - time to wait for port to become available
SERVER_STARTUP_TIMEOUT = 10.0

# File manager startup timeout (seconds)
FILE_MANAGER_STARTUP_TIMEOUT = 10.0

# Thread shutdown timeout (seconds)
THREAD_SHUTDOWN_TIMEOUT = 5.0

# Port release timeout (seconds)
PORT_RELEASE_TIMEOUT = 5.0

# Watchdog health check interval (seconds)
# Use a longer interval to reduce background wakeups and power use.
WATCHDOG_CHECK_INTERVAL = 10.0

# Switch file monitor check interval (seconds)
SWITCH_MONITOR_CHECK_INTERVAL = 1.0

# Deep idle mode threshold (seconds without external non-loopback requests)
DEEP_IDLE_IDLE_SECONDS = 300.0

# Deep idle mode low-frequency check intervals (seconds)
WATCHDOG_CHECK_INTERVAL_DEEP_IDLE = 30.0
SWITCH_MONITOR_CHECK_INTERVAL_DEEP_IDLE = 5.0

# Port check retry configuration
PORT_CHECK_RETRIES = 5
PORT_CHECK_RETRY_DELAY = 0.5

# =============================================================================
# Settings Keys
# =============================================================================

# Key for storing server settings in decky settings
SETTINGS_KEY = "server_settings"

# Individual setting keys
SETTING_RUNNING = "running"
SETTING_PORT = "port"
SETTING_DOWNLOAD_DIR = "download_dir"
SETTING_AUTO_COPY_TEXT = "auto_copy_text"
SETTING_PROMPT_UPLOAD_PATH = "prompt_upload_path"
SETTING_PREVENT_SLEEP_DURING_TRANSFER = "prevent_sleep_during_transfer"
SETTING_LANGUAGE = "language"

# WeType (微信输入法) clipboard sync settings
SETTING_WETYPE_ENABLED = "wetype_enabled"
SETTING_WETYPE_POLL_INTERVAL = "wetype_poll_interval"
SETTING_WETYPE_BACKEND = "wetype_clipboard_backend"
SETTING_WETYPE_DEVICE_NAME = "wetype_device_name"
