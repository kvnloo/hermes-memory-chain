"""Chain plugin on top of core read (#141876): anchor read, doc journal, provenance stubs."""
import json
from types import SimpleNamespace

import pytest

from agent.context_compressor import ContextCompressor
from agent.inline_tool_executors import _memory
from tools.memory_tool import MemoryStore, memory_tool


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("TERMINAL_ENV", "local")
    s = MemoryStore()
    s.load_from_disk()
    return s


def call(store, **args):
    return json.loads(memory_tool(target="memory", store=store, **args))


def test_anchor_read(store):
    assert call(store, action="add", content="Active note")["success"]
    result = call(store, action="read")
    assert result.get("success"), result
    assert result["entries"] == ["Active note"]
    assert "%" in result["usage"]


def test_journal_two_adds_keep_both_entries(store, tmp_path):
    agent = SimpleNamespace(_memory_store=store, _memory_manager=None)

    def inline(**args):
        return json.loads(_memory(agent, {"target": "memory", **args}, None))

    assert inline(action="add", content="Session journal: @doc:session-example")["success"]
    for text in ("First line\nkept verbatim.", "Second line\nkept verbatim."):
        assert inline(action="add", doc="session-example", content=text)["success"]
    doc = inline(action="read", doc="session-example")
    assert doc["entries"] == ["First line\nkept verbatim.", "Second line\nkept verbatim."]
    path = tmp_path / "memories/docs/session-example.md"
    assert path.read_text(encoding="utf-8") == "First line\nkept verbatim.\n§\nSecond line\nkept verbatim."


def test_anchor_inventory_uses_one_snapshot(store, monkeypatch):
    assert call(store, action="add", content="Notes: @doc:notes")["success"]
    assert call(store, action="add", doc="notes", content="Saved note")["success"]
    raw_read = MemoryStore._read_raw_checked
    first = True

    def next_snapshot(path):
        nonlocal first
        if path.name == "MEMORY.md":
            if not first:
                return "Anchor changed", True
            first = False
        return raw_read(path)

    monkeypatch.setattr(MemoryStore, "_read_raw_checked", staticmethod(next_snapshot))
    result = call(store, action="read")
    assert result.get("success"), result
    assert [row["name"] for row in result["chain_docs"]] == ["notes"]
    assert result.get("orphan_docs", []) == []


def test_lean_stub_names_the_doc_to_reread(store):
    payload = json.dumps({"success": True, "entries": ["n" * 2_000]})
    messages = []
    for i in range(8):
        name = "memory" if i == 0 else "terminal"
        args = {"action": "read", "target": "memory", "doc": "session-example"} if i == 0 else {}
        messages.extend([
            {"role": "assistant", "content": "", "tool_calls": [{
                "id": str(i), "type": "function", "function": {"name": name, "arguments": json.dumps(args)},
            }]},
            {"role": "tool", "tool_call_id": str(i), "tool_name": name, "content": payload},
        ])
    compressor = SimpleNamespace(_session_id="example", quiet_mode=True)
    compressed = ContextCompressor._demote_stale_tail_tools(compressor, messages, 0)
    stub = compressed[1]["content"]
    assert 'memory(action="read", target="memory", doc="session-example")' in stub
    assert "session_search" not in stub
    assert "session_search" in compressed[3]["content"]
