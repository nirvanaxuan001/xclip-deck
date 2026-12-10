"""Minimal `decky` stub so the plugin modules can be imported outside Decky.

The real loader injects this module; tests only need the constants and the
logger/emit surface used by the plugin code.
"""

import logging
import os
import tempfile

_ROOT = os.environ.get("DECKY_STUB_ROOT") or tempfile.mkdtemp(prefix="decky-stub-")
os.makedirs(_ROOT, exist_ok=True)

DECKY_VERSION = "3.3.1-stub"
DECKY_USER = "deck"
DECKY_USER_HOME = os.path.join(_ROOT, "home")
DECKY_HOME = os.path.join(_ROOT, "homebrew")
DECKY_PLUGIN_DIR = os.path.join(_ROOT, "plugin")
DECKY_PLUGIN_SETTINGS_DIR = os.path.join(DECKY_HOME, "settings", "xclip-deck")
DECKY_PLUGIN_RUNTIME_DIR = os.path.join(DECKY_HOME, "data", "xclip-deck")
DECKY_PLUGIN_LOG_DIR = os.path.join(DECKY_HOME, "logs", "xclip-deck")
DECKY_PLUGIN_LOG = os.path.join(DECKY_PLUGIN_LOG_DIR, "plugin.log")

for _path in (
    DECKY_USER_HOME,
    DECKY_PLUGIN_DIR,
    DECKY_PLUGIN_SETTINGS_DIR,
    DECKY_PLUGIN_RUNTIME_DIR,
    DECKY_PLUGIN_LOG_DIR,
):
    os.makedirs(_path, exist_ok=True)

logger = logging.getLogger("decky-stub")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("[stub] %(levelname)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.WARNING)

# The loader provides a settings store; tests run without one so the plugin
# falls back to its JSON backup file.
settings = None

emitted_events = []


async def emit(event, *args, **kwargs):
    emitted_events.append((event, args, kwargs))


def migrate_settings(*args, **kwargs):
    return None
