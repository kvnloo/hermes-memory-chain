"""memory-chain core: harness-neutral chain-doc logic, pure stdlib.

No ``tools.*`` / ``approval.*`` / ``hermes_*`` imports. Everything the host owns arrives through :class:`Host`:
the threat scanner, the file lock, raw file reads, and the two operations that need the host's own store engine
(re-reading the anchor, writing a doc). ``hermes_adapter.py`` wires Hermes to it; a CLI, CI runner or MCP server
supplies its own :class:`Host`.

MEMORY.md is an ANCHOR: an entry mentioning ``@doc:<name>`` chains the uncapped document
``memories/docs/<name>.md``. Docs are read/written only via ``doc='<name>'`` (target 'memory'); names are bare
filenames, so a doc cannot escape the memories dir. Writes to an unreferenced doc are refused.
"""

from __future__ import annotations

import contextvars
import copy
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, ContextManager, Optional

logger = logging.getLogger(__name__)

ENTRY_DELIMITER = "\n§\n"
DOCS_SUBDIR = "docs"
DOC_TARGET_PREFIX = "doc:"
_DOC_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
DOC_REF_PATTERN = re.compile(r"@doc:([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass(frozen=True)
class Host:
    """Callbacks the embedding harness supplies."""

    anchor_path: Callable[[], Path]                                   # MEMORY.md
    lock: Callable[[Path], ContextManager[Any]]                       # exclusive lock for a path
    read_raw: Callable[[Path], tuple[str, bool]]                      # (text, read_ok)
    parse_entries: Callable[[str], list[str]]
    scan: Callable[[str], list[str]]                                  # threat findings for a text ([] = clean)
    feature_enabled: Callable[[], bool]
    write_approval_on: Callable[[], bool]
    core_read: Callable[[Any], tuple[str, Optional[str]]]             # anchor read under the held lock -> (json, raw)
    write_doc: Callable[..., str]                                     # (store, name, action, content, old_text, new_text, operations)


# -- names --------------------------------------------------------------------------------------------------

def doc_name(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    name = raw.strip().removeprefix(DOC_TARGET_PREFIX).removesuffix(".md")
    return name if _DOC_NAME_RE.match(name) else None


def chain_doc_names(entries: list[str]) -> list[str]:
    return list(dict.fromkeys(n for e in entries for m in DOC_REF_PATTERN.findall(e) if (n := doc_name(m))))


def error(message: str, **extra: Any) -> str:
    return json.dumps({"success": False, "error": message, **extra}, ensure_ascii=False)


def normalize(action: Optional[str], target: Optional[str], doc: Any, operations: Any) -> tuple[str, Optional[str]]:
    """``(effective_target, effective_action)``: target defaults to 'memory'; ``doc`` without operations reads."""
    return (target or "memory"), (action or ("read" if doc and not operations else None))


# -- files --------------------------------------------------------------------------------------------------

def doc_path(h: Host, name: str) -> Path:
    return h.anchor_path().parent / DOCS_SUBDIR / f"{name}.md"


def doc_stats(h: Host, name: str) -> dict[str, Any]:
    raw, _ = h.read_raw(doc_path(h, name))
    entries = h.parse_entries(raw)
    return {"name": name, "entries": len(entries), "chars": len(ENTRY_DELIMITER.join(entries))}


def orphans(h: Host, referenced: set[str]) -> list[str]:
    docs_dir = h.anchor_path().parent / DOCS_SUBDIR
    if not docs_dir.is_dir():
        return []
    return sorted(n for p in docs_dir.glob("*.md") if (n := doc_name(p.stem)) and n not in referenced)


def sanitize(h: Host, entry: str, filename: str) -> str:
    if not entry or entry.startswith("[BLOCKED:"):
        return entry
    findings = h.scan(entry)
    if not findings:
        return entry
    logger.warning("Memory entry from %s blocked: %s", filename, ", ".join(findings))
    return (f"[BLOCKED: {filename} entry contained threat pattern(s): {', '.join(findings)}. Withheld from the "
            f"model-facing view; remove it with memory(action=remove) when you have the entry text.]")


def anchor_gate(h: Host, name: str, anchor_limit: int) -> Optional[dict[str, Any]]:
    """None when MEMORY.md references *name*; else the refusal dict. Call under the anchor lock."""
    raw, _ = h.read_raw(h.anchor_path())
    anchor = h.parse_entries(raw)
    if name in chain_doc_names(anchor):
        return None
    path = doc_path(h, name)
    if path.exists():
        return json.loads(error(
            f"Chain doc '{name}' exists at {path} but MEMORY.md no longer references it, so writes "
            f"are refused (reads still work). Re-link it with an entry naming '@doc:{name}', or "
            f"delete the file if the doc is no longer wanted."))
    hint = ""
    if len(ENTRY_DELIMITER.join(anchor)) >= anchor_limit:
        hint = (f" MEMORY.md is at its limit, and the reference entry itself costs anchor budget: free space "
                f"FIRST — fold an existing anchor entry into a chain doc or shorten entries — then add the "
                f"'@doc:{name}' reference, then write this doc.")
    return json.loads(error(
        f"Chain doc '{name}' is not referenced by MEMORY.md. Add an entry to memory naming it "
        f"(e.g. \"Dated memory chain: @doc:{name}\"), then retry." + hint))


# -- reads --------------------------------------------------------------------------------------------------

_DELEGATING: contextvars.ContextVar[bool] = contextvars.ContextVar("memory_chain_delegating", default=False)
_DOC_WRITE: contextvars.ContextVar[bool] = contextvars.ContextVar("memory_chain_doc_write", default=False)


def delegating() -> bool:
    return _DELEGATING.get()


def read_doc(h: Host, target: str, doc: str) -> str:
    if not h.feature_enabled():
        return error("Memory is not available to a hosted agent.")
    if target != "memory":
        return error("Chain docs hang off the MEMORY.md anchor: pass target='memory' together with "
                     "doc='<name>' (the 'user' profile has no chain).")
    if (name := doc_name(doc)) is None:
        return error(f"Invalid chain doc name {doc!r}. Use a bare filename — letters, digits, '.', '_', '-'.")
    path = doc_path(h, name)
    with h.lock(h.anchor_path()):
        raw, ok = h.read_raw(path)
        if not ok:
            return error(f"Could not read {path.name}: the file exists but could not be read right now. "
                         "Nothing was returned and nothing was changed — retry in a moment.")
        entries = list(dict.fromkeys(h.parse_entries(raw)))
    view = [sanitize(h, e, path.name) for e in entries]
    return json.dumps({
        "success": True, "target": target, "entries": view,
        "blocked": [i for i, (e, v) in enumerate(zip(entries, view)) if v != e],
        "usage": f"{len(ENTRY_DELIMITER.join(entries)):,} chars (chain doc — uncapped)"}, ensure_ascii=False)


def read_anchor(h: Host, store: Any) -> str:
    """The host's own ``read`` of the anchor plus the chain inventory, all under ONE hold of the anchor lock.
    Doc names come from the RAW anchor text (a ``[BLOCKED]``-masked entry still references its doc); the
    returned entries stay masked."""
    with h.lock(h.anchor_path()):
        token = _DELEGATING.set(True)
        try:
            raw_json, anchor_raw = h.core_read(store)
        finally:
            _DELEGATING.reset(token)
        resp = json.loads(raw_json)
        if not resp.get("success") or anchor_raw is None:
            return raw_json
        names = chain_doc_names(h.parse_entries(anchor_raw))
        resp["chain_docs"] = [doc_stats(h, n) for n in names]
        if orphaned := orphans(h, set(names)):
            resp["orphan_docs"] = [doc_stats(h, n) for n in orphaned]
    return json.dumps(resp, ensure_ascii=False)


# -- hook callbacks (host-agnostic) --------------------------------------------------------------------------

def on_memory_tool_call(h: Host, *, action, target, content, old_text, new_text, operations, store, extra) -> Optional[str]:
    if _DELEGATING.get():
        return None
    doc = extra.get("doc")
    # The agent's dispatch paths forward an omitted target as None, and the prompt teaches
    # memory(action="read", doc=...) and the bare {doc} shorthand: normalise before any comparison.
    target, action = normalize(action, target, doc, operations)
    if action == "read":
        if operations is not None or not (doc or target == "memory"):
            return None  # the host reports it
        if doc:
            return read_doc(h, target, doc)
        return read_anchor(h, store)
    if doc in (None, ""):
        return None
    if target != "memory":
        return error("Chain docs hang off the MEMORY.md anchor: pass target='memory' together with "
                     "doc='<name>' (the 'user' profile has no chain).")
    if (name := doc_name(doc)) is None:
        return error(f"Invalid chain doc name {doc!r}. Use a bare filename — letters, digits, '.', '_', '-' — "
                     "e.g. doc='conventions-2026-09'.")
    if h.write_approval_on():
        return error("Chain-doc writes are unavailable while memory write approval is on: a staged write would "
                     "replay against MEMORY.md, not the doc. Nothing was written.")
    token = _DOC_WRITE.set(True)
    try:
        return h.write_doc(store, name, action, content, old_text, new_text, operations)
    finally:
        _DOC_WRITE.reset(token)


def transform_schema(description: str, parameters: dict) -> dict:
    description = description.replace(
        "TARGETS: 'user'",
        "CHAIN DOCS: MEMORY.md is an ANCHOR — an entry mentioning '@doc:<name>' chains the document "
        "memories/docs/<name>.md, which has NO char limit (the anchor's limit is the only budget injected into "
        "the prompt). Read a chain doc with action='read', doc='<name>' (target defaults to 'memory'); write one "
        "with doc='<name>' — writes are refused until MEMORY.md references it. Use chain docs for the long tail of "
        "dated notes and keep the anchor small.\n\nTARGETS: 'user'", 1)
    parameters = copy.deepcopy(parameters)
    # The prompt teaches action='read', doc='<name>' with no target ('memory' is the default), so the schema must
    # not make target mandatory for the model.
    if required := [r for r in parameters.get("required", []) if r != "target"]:
        parameters["required"] = required
    else:
        parameters.pop("required", None)
    parameters["properties"]["doc"] = {"type": "string", "description": "Optional MEMORY.md chain document name."}
    return {"description": description, "parameters": parameters}


def transform_block(h: Host, target: str, block: str, anchor_entries: list[str]) -> Optional[str]:
    if target != "memory" or not block:
        return None
    names = chain_doc_names(list(anchor_entries))
    if not names:
        return None
    stats = [doc_stats(h, n) for n in names]
    line = ('\nChain docs (read on demand: memory(action="read", doc="<name>")): '
            + ", ".join(f"{s['name']} ({s['chars']:,} chars)" for s in stats))
    head, _, rest = block.partition("\n")          # sep line
    title, _, tail = rest.partition("\n")          # title [usage]
    return f"{head}\n{title}{line}\n{tail}"


def transform_stub(tool_name: str, tool_args: Optional[dict], stub: str, content: str) -> Optional[str]:
    if tool_name not in ("", "memory") or not tool_args or "success\": false" in content[:80].lower():
        return None
    target, action = normalize(tool_args.get("action"), tool_args.get("target"), tool_args.get("doc"),
                               tool_args.get("operations"))
    if action == "read" and target == "memory" and not tool_args.get("operations"):
        if doc := doc_name(tool_args.get("doc")):
            head = stub.split(" Recover with")[0].rstrip("]")
            head += "" if head.endswith(".") else "."
            return f'{head} Re-read with memory(action="read", target="memory", doc={json.dumps(doc)})]'
    return None


def veto(tool_name: str, args: Optional[dict]) -> Optional[dict]:
    """Store-level veto: refuse an anchor write that makes two ``@doc:`` names differ only by case, since they
    would share one file on a case-insensitive filesystem. Runs for every writer, not just the tool."""
    if tool_name != "memory_store_write" or _DOC_WRITE.get() or not args or args.get("target") != "memory":
        return None
    names = chain_doc_names(list(args.get("entries") or []))
    if chain_doc_names(list(args.get("added") or [])) and len({n.casefold() for n in names}) < len(names):
        return {"action": "block", "message": "Chain doc names must differ by more than case (they share one file "
                                              "on case-insensitive filesystems). Nothing was written."}
    return None
