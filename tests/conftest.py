"""Test harness: runs against a hermes-agent checkout that already has ../core-seam applied.

Point HERMES_AGENT_DIR at that checkout. The plugin is loaded from ../memory-chain by path, exactly the files
a user copies into ~/.hermes/plugins/.
"""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "memory-chain"
if os.environ.get("HERMES_AGENT_DIR"):
    sys.path.insert(0, os.environ["HERMES_AGENT_DIR"])
sys.path.insert(0, str(Path(__file__).resolve().parent))
pytest_plugins = ["direct_dispatch"]


def load_plugin():
    if "memory_chain" in sys.modules:
        return sys.modules["memory_chain"]
    spec = importlib.util.spec_from_file_location(
        "memory_chain", PLUGIN_DIR / "__init__.py", submodule_search_locations=[str(PLUGIN_DIR)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules["memory_chain"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def hermetic_home(tmp_path, monkeypatch):
    home = tmp_path / "hermes_home"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("TERMINAL_ENV", "local")
    return home
