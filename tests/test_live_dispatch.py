"""LIVE dispatch: the memory tool reached the way the agent reaches it (registry handler and the inline memory
executor in ``agent/inline_tool_executors.py``), with ``target`` ABSENT from the args. Both paths forward
``target=None`` to ``memory_tool``; the plugin must normalise it (xngg1021's catch 1 on port/v0.1)."""

import json
import re
from types import SimpleNamespace

import pytest

from conftest import load_plugin
from tools.memory_tool import MemoryStore, memory_tool

HOOKS = ("memory_tool_call", "transform_memory_schema", "transform_memory_block", "transform_compaction_stub",
         "pre_tool_call")


@pytest.fixture
def bus():
    from hermes_cli import plugins as p
    mgr = p.get_plugin_manager()
    mgr._discovered = True
    for name in HOOKS:
        mgr._hooks.pop(name, None)

    class Ctx:
        def register_hook(self, name, cb, **_):
            mgr._hooks.setdefault(name, []).append(cb)

    load_plugin().register(Ctx())
    s = MemoryStore()
    s.load_from_disk()
    assert json.loads(memory_tool(action="add", target="memory", content="Notes: @doc:notes", store=s))["success"]
    assert json.loads(memory_tool(action="add", target="memory", doc="notes", content="body", store=s))["success"]
    yield s
    for name in HOOKS:
        mgr._hooks.pop(name, None)


def _registry(store, args):
    from tools.registry import registry
    import tools.memory_tool  # noqa: F401  (registers the tool)
    return json.loads(registry.get_entry("memory").handler(args, store=store))


def _inline(store, args):
    from agent.inline_tool_executors import _memory
    agent = SimpleNamespace(_memory_store=store, _memory_manager=None)
    return json.loads(_memory(agent, args, None))


@pytest.fixture(params=[_registry, _inline], ids=["registry", "inline_executor"])
def dispatch(request, bus):
    return lambda args: request.param(bus, args)


def test_read_doc_with_target_absent(dispatch):
    out = dispatch({"action": "read", "doc": "notes"})
    assert out["success"] is True and out["entries"] == ["body"], out


def test_doc_shorthand_without_action_or_target_reads(dispatch):
    out = dispatch({"doc": "notes"})
    assert out["success"] is True and out["entries"] == ["body"], out


def test_write_doc_with_target_absent(dispatch):
    assert dispatch({"action": "add", "doc": "notes", "content": "more"})["success"] is True
    assert dispatch({"action": "read", "doc": "notes"})["entries"] == ["body", "more"]


def test_anchor_read_with_target_absent_has_inventory(dispatch):
    out = dispatch({"action": "read"})
    assert out["success"] is True and [d["name"] for d in out["chain_docs"]] == ["notes"], out


@pytest.mark.parametrize("args", [{"action": "read", "doc": "notes"}, {"doc": "notes"},
                                  {"action": "read", "target": "memory", "doc": "notes"}])
def test_compaction_stub_fires_for_every_taught_form(args):
    from conftest import load_plugin as lp
    chain = lp().chain
    stub = chain.on_compaction_stub(tool_name="memory", tool_args=args, stub="[x. Recover with session_search]",
                                    content=json.dumps({"success": True, "entries": ["b"]}))
    assert stub is not None and 'doc="notes"' in stub, stub


def test_schema_required_and_prompt_examples_agree(bus):
    from tools.memory_tool import _build_memory_schema_overrides
    schema = _build_memory_schema_overrides()
    bus.load_from_disk()
    taught = schema["description"] + (bus.format_for_system_prompt("memory") or "")
    assert re.search(r"""action=.read., doc=""", taught), taught
    assert "target" not in schema["parameters"].get("required", [])
