"""memory-chain: chain documents for the built-in memory, entirely behind the memory_* hooks.

Needs the core memory hook bus + store-level veto seam (see ../core-seam).
"""

from __future__ import annotations

from . import hermes_adapter as chain


def register(ctx) -> None:
    ctx.register_hook("memory_tool_call", chain.on_memory_tool_call)
    ctx.register_hook("transform_memory_schema", chain.on_memory_schema)
    ctx.register_hook("transform_memory_block", chain.on_memory_block)
    ctx.register_hook("transform_compaction_stub", chain.on_compaction_stub)
    ctx.register_hook("pre_tool_call", chain.on_pre_tool_call)  # store-level veto events
