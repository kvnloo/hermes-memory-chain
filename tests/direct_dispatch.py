"""pytest plugin: stand in for "memory-chain is enabled" by routing the memory_* seams straight to the plugin's
callbacks (no plugin discovery). Used by the chain-doc tests and by the contract run (``-p direct_dispatch``).
Tests that request the ``bus``, ``installed`` or ``no_plugin`` fixture wire the real bus themselves and are skipped."""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

PLUGIN_DIR = Path(os.environ.get("MEMORY_CHAIN_DIR") or Path(__file__).resolve().parents[1] / "memory-chain")


def _plugin():
    if "memory_chain" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "memory_chain", PLUGIN_DIR / "__init__.py", submodule_search_locations=[str(PLUGIN_DIR)])
        mod = importlib.util.module_from_spec(spec)
        sys.modules["memory_chain"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["memory_chain"]


@pytest.fixture(autouse=True)
def _memory_chain_direct(monkeypatch, request):
    if {"bus", "installed", "no_plugin"} & set(request.fixturenames):
        return
    from tools import memory_hooks

    callbacks: dict[str, list] = {}

    class _Ctx:
        def register_hook(self, name, cb, **_):
            callbacks.setdefault(name, []).append(cb)

    _plugin().register(_Ctx())
    monkeypatch.setattr(memory_hooks, "first", lambda hook, **kw: next(
        (r for cb in callbacks.get(hook, []) if (r := cb(**kw)) is not None), None))
