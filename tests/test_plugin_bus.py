"""memory-chain over the real plugin bus (the chain-doc tests stub the bus with direct dispatch)."""

import json
import shutil

import pytest

from conftest import PLUGIN_DIR, load_plugin
from tools.memory_tool import MemoryStore, memory_tool

HOOKS = ("memory_tool_call", "transform_memory_schema", "transform_memory_block", "transform_compaction_stub",
         "pre_tool_call")


def _wire(mgr, with_plugin=True):
    mgr._discovered = True
    for name in HOOKS:
        mgr._hooks.pop(name, None)

    class Ctx:
        def register_hook(self, name, cb, **_):
            mgr._hooks.setdefault(name, []).append(cb)

    if with_plugin:
        load_plugin().register(Ctx())


@pytest.fixture
def bus():
    from hermes_cli import plugins as p
    mgr = p.get_plugin_manager()
    _wire(mgr)
    s = MemoryStore()
    s.load_from_disk()
    yield mgr, s
    for name in HOOKS:
        mgr._hooks.pop(name, None)


@pytest.fixture
def no_plugin():
    from hermes_cli import plugins as p
    mgr = p.get_plugin_manager()
    _wire(mgr, with_plugin=False)
    s = MemoryStore()
    s.load_from_disk()
    return s


def call(store, **kw):
    return json.loads(memory_tool(store=store, **kw))


def test_doc_round_trip_through_the_bus(bus):
    _, s = bus
    assert call(s, action="add", target="memory", content="Notes: @doc:notes")["success"]
    assert call(s, action="add", target="memory", doc="notes", content="x" * 5000)["success"]
    assert call(s, action="read", target="memory", doc="notes")["entries"] == ["x" * 5000]


def test_without_the_plugin_doc_is_inert_and_core_read_works(no_plugin):
    """Flipped from the arm-B original: ``read`` is core's now (#141876), so without the plugin it must
    SUCCEED; only ``doc`` is inert (ignored, the write lands in the anchor)."""
    s = no_plugin
    assert call(s, action="add", target="memory", content="note", doc="ignored")["success"] is True
    result = call(s, action="read", target="memory")
    assert result["success"] is True and result["entries"] == ["note"]
    assert "chain_docs" not in result  # the inventory is the plugin's


def test_anchor_read_is_core_read_plus_inventory(bus):
    _, s = bus
    call(s, action="add", target="memory", content="Notes: @doc:notes")
    call(s, action="add", target="memory", doc="notes", content="body")
    result = call(s, action="read", target="memory")
    assert result["success"] and result["entries"] == ["Notes: @doc:notes"]
    assert [d["name"] for d in result["chain_docs"]] == ["notes"] and "usage" in result


def test_a_raising_plugin_does_not_break_core_writes(bus):
    mgr, s = bus
    mgr._hooks["memory_tool_call"].insert(0, lambda **_: 1 / 0)
    assert call(s, action="add", target="memory", content="still works")["success"] is True


def test_schema_and_block_seams_fire(bus):
    from tools.memory_tool import _build_memory_schema_overrides

    _, s = bus
    schema = _build_memory_schema_overrides()
    assert "doc" in schema["parameters"]["properties"]
    assert "read" in schema["parameters"]["properties"]["action"]["enum"]  # advertised by core, not the plugin
    call(s, action="add", target="memory", content="Notes: @doc:notes")
    call(s, action="add", target="memory", doc="notes", content="body")
    s.load_from_disk()
    block = s.format_for_system_prompt("memory")
    assert "Chain docs" in block and "notes" in block and "body" not in block


def test_store_veto_blocks_case_colliding_doc_names_for_every_writer(bus):
    from tools.memory_tool import apply_memory_pending

    _, s = bus
    assert s.add("memory", "First: @doc:Alpha")["success"]
    refused = s.add("memory", "Second: @doc:alpha")
    assert refused["success"] is False and "differ by more than case" in refused["error"]
    pending = apply_memory_pending({"action": "add", "target": "memory", "content": "Third: @doc:ALPHA"}, s)
    assert pending.get("success") is False
    assert s.add("memory", "Fine: @doc:beta")["success"]


def test_store_veto_ignores_doc_bodies(bus):
    _, s = bus
    call(s, action="add", target="memory", content="Chain: @doc:Alpha")
    call(s, action="add", target="memory", content="Chain: @doc:beta")
    # a doc body that merely mentions colliding names is not an anchor write
    assert call(s, action="add", target="memory", doc="beta", content="see @doc:alpha and @doc:ALPHA")["success"]


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """The real install path: copy the plugin dir into $HERMES_HOME/plugins/ and enable it in config.yaml."""
    home = tmp_path / "installed_home"
    (home / "plugins").mkdir(parents=True)
    shutil.copytree(PLUGIN_DIR, home / "plugins" / "memory-chain", ignore=shutil.ignore_patterns("__pycache__"))
    (home / "config.yaml").write_text("plugins:\n  enabled:\n    - memory-chain\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    from hermes_cli import plugins as p
    mgr = p.PluginManager()
    monkeypatch.setattr(p, "_plugin_manager", mgr, raising=False)
    mgr.discover_and_load(force=True)
    yield mgr


def test_user_plugin_dir_is_discovered_and_hooks_registered(installed):
    plugin = next(p for p in installed.list_plugins() if p["name"] == "memory-chain")
    assert plugin["enabled"] is True and plugin["source"] == "user", plugin
    for hook in HOOKS:
        assert installed._hooks.get(hook), hook


def test_installed_plugin_drives_a_real_write(installed):
    s = MemoryStore()
    s.load_from_disk()
    assert call(s, action="add", target="memory", content="Notes: @doc:notes")["success"]
    assert call(s, action="add", target="memory", doc="notes", content="y" * 4000)["success"]
    assert call(s, action="read", target="memory", doc="notes")["entries"] == ["y" * 4000]
