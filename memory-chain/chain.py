"""Chain-doc behaviour. Core owns ``read`` of the anchor (#141876); this plugin owns ``doc``. MEMORY.md is an ANCHOR: an entry mentioning ``@doc:<name>`` chains the uncapped document
``memories/docs/<name>.md``. Docs are read/written only via ``target='memory'`` + ``doc='<name>'``; names are bare
filenames, so a doc cannot escape the memories dir. Writes to an unreferenced doc are refused."""

from __future__ import annotations

import contextlib
import contextvars
import copy
import json
import logging
import re
import sys
from typing import Any, Optional

from tools.memory_tool_store import ENTRY_DELIMITER, MemoryStore

logger = logging.getLogger(__name__)

DOCS_SUBDIR = "docs"
DOC_TARGET_PREFIX = "doc:"
_DOC_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
DOC_REF_PATTERN = re.compile(r"@doc:([A-Za-z0-9][A-Za-z0-9._-]*)")
_UNCAPPED = sys.maxsize  # a chain doc's "limit": every core budget check passes without core knowing about docs


def doc_name(raw: Any) -> Optional[str]:
    if not isinstance(raw, str):
        return None
    name = raw.strip().removeprefix(DOC_TARGET_PREFIX).removesuffix(".md")
    return name if _DOC_NAME_RE.match(name) else None


def chain_doc_names(entries: list[str]) -> list[str]:
    return list(dict.fromkeys(n for e in entries for m in DOC_REF_PATTERN.findall(e) if (n := doc_name(m))))


def _error(message: str, **extra: Any) -> str:
    return json.dumps({"success": False, "error": message, **extra}, ensure_ascii=False)


def _anchor_path():
    return MemoryStore._path_for("memory")


def _doc_path(name: str):
    return _anchor_path().parent / DOCS_SUBDIR / f"{name}.md"


def _sanitize(entry: str, filename: str) -> str:
    from approval.threat_patterns import scan_for_threats
    if not entry or entry.startswith("[BLOCKED:"):
        return entry
    findings = scan_for_threats(entry, scope="strict")
    if not findings:
        return entry
    logger.warning("Memory entry from %s blocked: %s", filename, ", ".join(findings))
    return (f"[BLOCKED: {filename} entry contained threat pattern(s): {', '.join(findings)}. Withheld from the "
            f"model-facing view; remove it with memory(action=remove) when you have the entry text.]")


def _doc_stats(name: str) -> dict[str, Any]:
    raw, _ = MemoryStore._read_raw_checked(_doc_path(name))
    entries = MemoryStore._parse_entries(raw)
    return {"name": name, "entries": len(entries), "chars": len(ENTRY_DELIMITER.join(entries))}


def _orphans(referenced: set[str]) -> list[str]:
    docs_dir = _anchor_path().parent / DOCS_SUBDIR
    if not docs_dir.is_dir():
        return []
    return sorted(n for p in docs_dir.glob("*.md") if (n := doc_name(p.stem)) and n not in referenced)


class _DocView(MemoryStore):
    """A MemoryStore whose single target is one chain doc, so core's validation, matching, batch and
    atomic-write paths run unchanged. Uncapped via a huge limit; the anchor gate runs under the anchor lock."""

    def __init__(self, parent: MemoryStore, name: str):
        super().__init__(memory_char_limit=_UNCAPPED, user_char_limit=_UNCAPPED,
                         memory_enabled=parent.memory_enabled, user_profile_enabled=parent.user_profile_enabled)
        self._name = name
        self._anchor_limit = parent.memory_char_limit  # the anchor's cap, only to word the "no headroom" refusal

    def _path_for(self, target):  # type: ignore[override]
        return _doc_path(self._name)

    def _usage(self, target):
        return f"{self._char_count(target):,}/uncapped"

    def _mutate(self, target, mutate, *, skip_drift=False):
        with MemoryStore._file_lock(_anchor_path()):
            if (gate := self._anchor_gate()) is not None:
                return gate
            return super()._mutate(target, mutate, skip_drift=skip_drift)

    def _anchor_gate(self) -> Optional[dict[str, Any]]:
        raw, _ = MemoryStore._read_raw_checked(_anchor_path())
        if self._name in chain_doc_names(MemoryStore._parse_entries(raw)):
            return None
        path = _doc_path(self._name)
        if path.exists():
            return json.loads(_error(
                f"Chain doc '{self._name}' exists at {path} but MEMORY.md no longer references it, so writes "
                f"are refused (reads still work). Re-link it with an entry naming '@doc:{self._name}', or "
                f"delete the file if the doc is no longer wanted."))
        hint = ""
        anchor = MemoryStore._parse_entries(raw)
        if len(ENTRY_DELIMITER.join(anchor)) >= self._anchor_limit:
            hint = (f" MEMORY.md is at its limit, and the reference entry itself costs anchor budget: free space "
                    f"FIRST — fold an existing anchor entry into a chain doc or shorten entries — then add the "
                    f"'@doc:{self._name}' reference, then write this doc.")
        return json.loads(_error(
            f"Chain doc '{self._name}' is not referenced by MEMORY.md. Add an entry to memory naming it "
            f"(e.g. \"Dated memory chain: @doc:{self._name}\"), then retry." + hint))



_DELEGATING: contextvars.ContextVar[bool] = contextvars.ContextVar("memory_chain_delegating", default=False)
_DOC_WRITE: contextvars.ContextVar[bool] = contextvars.ContextVar("memory_chain_doc_write", default=False)


def _read_doc(target: str, doc: str) -> str:
    from tools.context import host_feature_enabled
    if not host_feature_enabled("builtin_memory"):
        return _error("Memory is not available to a hosted agent.")
    if target != "memory":
        return _error("Chain docs hang off the MEMORY.md anchor: pass target='memory' together with "
                      "doc='<name>' (the 'user' profile has no chain).")
    if (name := doc_name(doc)) is None:
        return _error(f"Invalid chain doc name {doc!r}. Use a bare filename — letters, digits, '.', '_', '-'.")
    path = _doc_path(name)
    with MemoryStore._file_lock(_anchor_path()):
        raw, ok = MemoryStore._read_raw_checked(path)
        if not ok:
            return _error(f"Could not read {path.name}: the file exists but could not be read right now. "
                          "Nothing was returned and nothing was changed — retry in a moment.")
        entries = list(dict.fromkeys(MemoryStore._parse_entries(raw)))
    view = [_sanitize(e, path.name) for e in entries]
    return json.dumps({
        "success": True, "target": target, "entries": view,
        "blocked": [i for i, (e, v) in enumerate(zip(entries, view)) if v != e],
        "usage": f"{len(ENTRY_DELIMITER.join(entries)):,} chars (chain doc — uncapped)"}, ensure_ascii=False)


class _HeldAnchorView(MemoryStore):
    """The caller's store, seen while the anchor lock is ALREADY held (flock is not re-entrant across file
    descriptors): the anchor's own lock becomes a no-op, other paths lock normally, and the raw anchor text core
    reads is captured, so the chain inventory comes from the very snapshot core returned, unmasked."""

    def __init__(self, parent: MemoryStore):  # noqa: super().__init__ deliberately skipped: share parent state
        self.__dict__.update(parent.__dict__)
        self.anchor_raw: Optional[str] = None

    def _file_lock(self, path):  # type: ignore[override]
        if path == _anchor_path():
            return contextlib.nullcontext()
        return MemoryStore._file_lock(path)

    def _read_raw_checked(self, path):  # type: ignore[override]
        raw, ok = MemoryStore._read_raw_checked(path)
        if path == _anchor_path() and ok:
            self.anchor_raw = raw
        return raw, ok


def _read_anchor(**call: Any) -> str:
    """Core's own ``read`` of the anchor plus the chain inventory, all under ONE hold of the anchor lock.
    Referenced doc names come from the RAW anchor entries (a ``[BLOCKED]``-masked entry still references its
    doc); the returned entries stay masked."""
    from tools.memory_tool import memory_tool
    if call.get("target") != "memory":
        return memory_tool(**call)
    with MemoryStore._file_lock(_anchor_path()):
        view = _HeldAnchorView(call["store"])
        token = _DELEGATING.set(True)
        try:
            raw = memory_tool(**{**call, "store": view})
        finally:
            _DELEGATING.reset(token)
        resp = json.loads(raw)
        if not resp.get("success") or view.anchor_raw is None:
            return raw
        names = chain_doc_names(MemoryStore._parse_entries(view.anchor_raw))
        resp["chain_docs"] = [_doc_stats(n) for n in names]
        if orphans := _orphans(set(names)):
            resp["orphan_docs"] = [_doc_stats(n) for n in orphans]
    return json.dumps(resp, ensure_ascii=False)


def _normalize(action: Optional[str], target: Optional[str], doc: Any, operations: Any) -> tuple[str, Optional[str]]:
    """``(effective_target, effective_action)``: target defaults to 'memory'; ``doc`` without operations is a read."""
    return (target or "memory"), (action or ("read" if doc and not operations else None))


def on_memory_tool_call(*, action, target, content, old_text, new_text, operations, store, extra, **_):
    if _DELEGATING.get():
        return None
    doc = extra.get("doc")
    # The agent's dispatch paths (registry + inline executor) forward an omitted target as None, and the prompt
    # teaches memory(action="read", doc=...) and the bare {doc} shorthand: normalise before any comparison.
    target, action = _normalize(action, target, doc, operations)
    if action == "read":
        if operations is not None or not (doc or target == "memory"):
            return None  # core reports it
        if doc:
            return _read_doc(target, doc)
        return _read_anchor(action="read", target=target, store=store)
    if doc in (None, ""):
        return None
    from tools.memory_tool import memory_tool
    if target != "memory":
        return _error("Chain docs hang off the MEMORY.md anchor: pass target='memory' together with "
                      "doc='<name>' (the 'user' profile has no chain).")
    if (name := doc_name(doc)) is None:
        return _error(f"Invalid chain doc name {doc!r}. Use a bare filename — letters, digits, '.', '_', '-' — "
                      "e.g. doc='conventions-2026-09'.")
    from approval import write_approval as wa
    if wa.write_approval_enabled(wa.MEMORY):
        return _error("Chain-doc writes are unavailable while memory write approval is on: a staged write would "
                      "replay against MEMORY.md, not the doc. Nothing was written.")
    view = _DocView(store, name)
    token = _DOC_WRITE.set(True)
    try:
        return memory_tool(action=action, target="memory", content=content, old_text=old_text, new_text=new_text,
                           operations=operations, store=view)
    finally:
        _DOC_WRITE.reset(token)


def on_memory_schema(*, description, parameters, **_):
    description = description.replace(
        "TARGETS: 'user'",
        "CHAIN DOCS: MEMORY.md is an ANCHOR — an entry mentioning '@doc:<name>' chains the document "
        "memories/docs/<name>.md, which has NO char limit (the anchor's limit is the only budget injected into "
        "the prompt). Read a chain doc with action='read', doc='<name>' (target defaults to 'memory'); write one with "
        "doc='<name>' — writes are refused until MEMORY.md references it. Use chain docs for the long tail of "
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


def on_memory_block(*, target, block, store, **_):
    if target != "memory" or not block:
        return None
    names = chain_doc_names(list(store.memory_entries))
    if not names:
        return None
    stats = [_doc_stats(n) for n in names]
    line = ('\nChain docs (read on demand: memory(action="read", doc="<name>")): '
            + ", ".join(f"{s['name']} ({s['chars']:,} chars)" for s in stats))
    head, sep, rest = block.partition("\n")          # sep line
    title, sep2, tail = rest.partition("\n")         # title [usage]
    return f"{head}\n{title}{line}\n{tail}"


def on_compaction_stub(*, tool_name, tool_args, stub, content, **_):
    if tool_name not in ("", "memory") or not tool_args or "success\": false" in content[:80].lower():
        return None
    target, action = _normalize(tool_args.get("action"), tool_args.get("target"), tool_args.get("doc"),
                                tool_args.get("operations"))
    if action == "read" and target == "memory" and not tool_args.get("operations"):
        if doc := doc_name(tool_args.get("doc")):
            head = stub.split(" Recover with")[0].rstrip("]")
            head += "" if head.endswith(".") else "."
            return f'{head} Re-read with memory(action="read", target="memory", doc={json.dumps(doc)})]'
    return None


def on_pre_tool_call(tool_name: str = "", args: Optional[dict] = None, **_) -> Optional[dict]:
    """Store-level veto (core seam): refuse an anchor write that makes two ``@doc:`` names differ only by case,
    since they would share one file on a case-insensitive filesystem. Runs for every writer, not just the tool."""
    if tool_name != "memory_store_write" or _DOC_WRITE.get() or not args or args.get("target") != "memory":
        return None
    names = chain_doc_names(list(args.get("entries") or []))
    if chain_doc_names(list(args.get("added") or [])) and len({n.casefold() for n in names}) < len(names):
        return {"action": "block", "message": "Chain doc names must differ by more than case (they share one file "
                                              "on case-insensitive filesystems). Nothing was written."}
    return None
