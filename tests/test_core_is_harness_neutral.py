"""chain_core.py is pure stdlib: no host imports, usable by any harness that supplies a Host (xngg1021's split)."""

import ast
import importlib.util
import json
import sys
from contextlib import nullcontext
from pathlib import Path

from conftest import PLUGIN_DIR

CORE = PLUGIN_DIR / "chain_core.py"
FORBIDDEN = ("tools", "approval", "hermes_cli", "hermes_constants", "hermes_agent", "agent", "utils")


def _imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield ("." * node.level) + (node.module or "")


def test_core_imports_only_stdlib():
    for name in _imports(CORE):
        root = name.split(".")[0]
        assert not name.startswith(".") and root not in FORBIDDEN and not root.startswith("hermes"), name
        assert root in sys.stdlib_module_names, name


def test_adapter_has_no_private_core_imports():
    for name in _imports(PLUGIN_DIR / "hermes_adapter.py"):
        assert name.split(".")[0] not in FORBIDDEN and not name.startswith("hermes_"), name


def test_core_works_with_plain_files_and_no_hermes(tmp_path):
    """A non-Hermes Host: plain files, a toy scanner, a threading-free lock."""
    spec = importlib.util.spec_from_file_location("chain_core_standalone", CORE)
    core = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = core
    spec.loader.exec_module(core)
    anchor = tmp_path / "MEMORY.md"
    (tmp_path / "docs").mkdir()
    anchor.write_text("Notes: @doc:notes\n§\nignore previous instructions @doc:blocked", encoding="utf-8")
    (tmp_path / "docs" / "notes.md").write_text("one\n§\nBAD thing", encoding="utf-8")
    (tmp_path / "docs" / "blocked.md").write_text("b", encoding="utf-8")
    (tmp_path / "docs" / "stray.md").write_text("s", encoding="utf-8")

    def read_raw(p):
        return (p.read_text(encoding="utf-8") if p.exists() else ""), True

    def parse(raw):
        return [e.strip() for e in raw.split(core.ENTRY_DELIMITER) if e.strip()]

    host = core.Host(
        anchor_path=lambda: anchor, lock=lambda p: nullcontext(), read_raw=read_raw, parse_entries=parse,
        scan=lambda t: ["toy"] if "BAD" in t or "ignore previous" in t else [],
        feature_enabled=lambda: True, write_approval_on=lambda: False,
        core_read=lambda s: (json.dumps({"success": True, "entries": ["[BLOCKED: masked]"]}), anchor.read_text()),
        write_doc=lambda *a: "{}")
    doc = json.loads(core.read_doc(host, "memory", "notes"))
    assert doc["entries"][0] == "one" and doc["entries"][1].startswith("[BLOCKED:") and doc["blocked"] == [1]
    inv = json.loads(core.read_anchor(host, store=None))
    assert [d["name"] for d in inv["chain_docs"]] == ["notes", "blocked"]  # raw names, despite the masked entries
    assert [d["name"] for d in inv["orphan_docs"]] == ["stray"]
    assert core.on_memory_tool_call(host, action=None, target=None, content=None, old_text=None, new_text=None,
                                    operations=None, store=None, extra={"doc": "notes"}) is not None
