"""Hermes adapter for memory-chain: wires the host callbacks into the pure ``chain_core``.

Imports nothing private from Hermes core. Everything it needs arrives as hook kwargs: ``host`` (re-entry point,
threat scanner, feature gate, write-approval flag; core seam, ``tools/memory_hooks.host_services``) and ``store``
(whose class supplies the lock, raw read, entry parser and path helpers, and is subclassed for doc writes).
"""

from __future__ import annotations

import contextlib
import sys
from typing import Any, Optional

from . import chain_core as core

_UNCAPPED = sys.maxsize  # a chain doc's "limit": every host budget check passes without the host knowing about docs


def _make_host(store: Any, services: Any = None) -> core.Host:
    cls = type(store)
    return core.Host(
        anchor_path=lambda: cls._path_for("memory"),
        lock=cls._file_lock,
        read_raw=cls._read_raw_checked,
        parse_entries=cls._parse_entries,
        scan=getattr(services, "scan", lambda text: []),
        feature_enabled=getattr(services, "feature_enabled", lambda: True),
        write_approval_on=getattr(services, "write_approval_on", lambda: False),
        core_read=lambda s: _core_read(services, s),
        write_doc=lambda s, name, *a: _write_doc(services, s, name, *a),
    )


def _held_view(parent: Any) -> Any:
    """The caller's store while the anchor lock is ALREADY held (flock is not re-entrant across fds): the
    anchor's own lock is a no-op, other paths lock normally, and the raw anchor text the host's read sees is
    captured, so the inventory comes from the very snapshot the host returned, unmasked."""
    cls = type(parent)

    class _HeldAnchorView(cls):  # type: ignore[valid-type, misc]
        def __init__(self):  # state is shared with the parent; the parent's __init__ is deliberately skipped
            self.__dict__.update(parent.__dict__)
            self.anchor_raw: Optional[str] = None

        def _file_lock(self, path):
            return contextlib.nullcontext() if path == cls._path_for("memory") else cls._file_lock(path)

        def _read_raw_checked(self, path):
            raw, ok = cls._read_raw_checked(path)
            if path == cls._path_for("memory") and ok:
                self.anchor_raw = raw
            return raw, ok

    return _HeldAnchorView()


def _core_read(services: Any, store: Any) -> tuple[str, Optional[str]]:
    view = _held_view(store)
    return services.memory_tool(action="read", target="memory", store=view), view.anchor_raw


def _doc_view(services: Any, parent: Any, name: str) -> Any:
    cls = type(parent)
    h = _make_host(parent, services)

    class _DocView(cls):  # type: ignore[valid-type, misc]
        """A store whose single target is one chain doc, so the host's validation, matching, batch and
        atomic-write paths run unchanged. Uncapped via a huge limit; the anchor gate runs under the anchor lock."""

        def __init__(self):
            super().__init__(memory_char_limit=_UNCAPPED, user_char_limit=_UNCAPPED,
                             memory_enabled=parent.memory_enabled, user_profile_enabled=parent.user_profile_enabled)
            self._anchor_limit = parent.memory_char_limit  # only to word the "no headroom" refusal

        def _path_for(self, target):  # type: ignore[override]
            return core.doc_path(h, name)

        def _usage(self, target):
            return f"{self._char_count(target):,}/uncapped"

        def _mutate(self, target, mutate, *, skip_drift=False):
            with h.lock(h.anchor_path()):
                if (gate := core.anchor_gate(h, name, self._anchor_limit)) is not None:
                    return gate
                return super()._mutate(target, mutate, skip_drift=skip_drift)

    return _DocView()


def _write_doc(services, store, name, action, content, old_text, new_text, operations) -> str:
    view = _doc_view(services, store, name)
    return services.memory_tool(action=action, target="memory", content=content, old_text=old_text,
                                new_text=new_text, operations=operations, store=view)


# -- hook callbacks -----------------------------------------------------------------------------------------

def on_memory_tool_call(*, action, target, content, old_text, new_text, operations, store, extra, host=None, **_):
    if core.delegating():
        return None
    return core.on_memory_tool_call(
        _make_host(store, host), action=action, target=target, content=content, old_text=old_text,
        new_text=new_text, operations=operations, store=store, extra=extra)


def on_memory_schema(*, description, parameters, **_):
    return core.transform_schema(description, parameters)


def on_memory_block(*, target, block, store, **_):
    return core.transform_block(_make_host(store), target, block, list(store.memory_entries))


def on_compaction_stub(*, tool_name, tool_args, stub, content, **_):
    return core.transform_stub(tool_name, tool_args, stub, content)


def on_pre_tool_call(tool_name: str = "", args: Optional[dict] = None, **_) -> Optional[dict]:
    return core.veto(tool_name, args)
