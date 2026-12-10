"""Shared bootstrap for the plugin unit tests.

Keeps the stub root short (AF_UNIX socket paths are limited to ~104 bytes) and
puts the plugin modules on sys.path the same way Decky does at runtime.
"""

import os
import sys
import tempfile

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(TEST_DIR)
STUB_DIR = os.path.join(TEST_DIR, "stubs")

WORK_DIR = os.environ.get("XCLIP_DECK_TEST_ROOT") or tempfile.mkdtemp(
    prefix="xcd-", dir="/tmp"
)
os.makedirs(WORK_DIR, exist_ok=True)
os.environ["DECKY_STUB_ROOT"] = WORK_DIR

for _path in (STUB_DIR, os.path.join(PROJECT_DIR, "py_modules"), PROJECT_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)
