# Port notes (v0.1)

- Plugin: `memory-chain/` (`plugin.yaml`, `__init__.py`, `chain.py`), ported from the memv3 arm-B plugin. Changes from arm B: dropped its own `read` (core's, #141876), the anchor read now delegates to core and adds `chain_docs`/`orphan_docs`, added a `pre_tool_call` subscriber for the `memory_store_write` veto.
- Discovery: user plugins under `$HERMES_HOME/plugins/<name>/` with `plugin.yaml` + `__init__.py` `register(ctx)`; opt-in through `plugins.enabled` (read from hermes_cli/plugins.py at `f7373501`).
- Seam: two copies of the same three commits, one on upstream main `f7373501`, one on `f7373501` + `memv3-fix` (`d9e5cc08`). The second needed one conflict resolved in `MemoryStore._mutate` (the fix's echo scrubbing sits next to the veto).
- `hermes plugins install <repo>` not tried.
- CI: `ci/ci.yml` is the workflow, not yet active (needs a `workflows`-scoped push to place it in `.github/workflows/`). Its exact steps (main + floor patches + seam, then core seam tests and `tests/`) were replayed on the box: 93 + 29 passed.
- Numbers: plugin tests 29; 138-test contract 138/138; core memory + loader tests 221, no plugin. Not run through the live `hermes` entry point (throwaway tree on the box only).
