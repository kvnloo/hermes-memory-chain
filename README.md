# hermes-memory-chain

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) memory plugin: `@doc:` chain docs, a memory prompt block, and compaction stubs that carry provenance pointers (which doc to re-read, and how) instead of a fixed recency window.

> **Status:** v0.1, tested (numbers below). **The plugin needs a small change in Hermes core**: a memory hook bus plus a store-level write veto (94 lines added, 7 removed, in 6 files). That change is not in upstream Hermes yet. Until it lands, install it from [`core-seam/`](core-seam/) or the plugin will not do anything.

## Where this came from

This plugin came out of the memory RFC discussion in **[NousResearch/hermes-agent#143379](https://github.com/NousResearch/hermes-agent/issues/143379)**. The thread agreed on a split: the safety floor (restoring memory `read` and sanitising write-path echoes) goes into Hermes core, and the opt-in doc-chain behaviour ships as its own plugin. This repo is that plugin.

## What the plugin does

- `@doc:<name>` in `MEMORY.md` chains an uncapped child doc at `memories/docs/<name>.md`; the tool reaches it with `target='memory'` + `doc='<name>'`.
- `transform_memory_schema` advertises `doc`; `transform_memory_block` builds the prompt block (anchor plus a doc listing, never doc bodies); `transform_compaction_stub` writes compaction stubs that name the doc and the call to re-read it.
- A `pre_tool_call` subscriber on the store-level veto refuses an anchor write that makes two `@doc:` names differ only by case.
- Layout: `memory-chain/chain_core.py` is pure stdlib (zero `tools.*` / `approval.*` / `hermes_*` imports; the scanner, lock and store engine arrive as a `Host` of callbacks), so another harness can reuse it; `memory-chain/hermes_adapter.py` is the thin Hermes wrapper, wired from the seam's `host` services. `hermes plugins validate` on `memory-chain/`: 0 warnings.
- It does **not** carry its own `read`. Core `read` comes from [#141876](https://github.com/NousResearch/hermes-agent/pull/141876); the plugin only adds the chain inventory to a core anchor read.

## Requirements: the core seam

The hooks the plugin subscribes to do not exist on upstream Hermes main. [`core-seam/`](core-seam/) holds them as patches, kept separate so they can become an upstream PR:

| directory | apply on |
|---|---|
| `core-seam/against-main-f7373501/` | upstream main `f7373501` |
| `core-seam/floor-141876/` | upstream main `f7373501`; the read-restore and echo-chokepoint fixes the plugin relies on (#141876 plus follow-ups, 7 commits, +489/-67 in 8 files; branch `memv3-fix` @ `d9e5cc08`). Apply this first. |
| `core-seam/against-main-plus-memv3-fix/` | the seam on top of the floor patches (the plugin's tested configuration) |

```bash
cd hermes-agent && git checkout <base>
git am /path/to/hermes-memory-chain/core-seam/<dir>/*.patch
# tested configuration: floor-141876/*.patch, then against-main-plus-memv3-fix/*.patch
```

Size against main: `tools/memory_hooks.py` +33, `tools/memory_tool.py` +33/-6, `tools/memory_tool_store.py` +9/-1, `agent/context_compressor_tail.py` +14, `hermes_cli/plugins.py` +4, `agent/inline_tool_executors.py` +1: **+94/-7** of code (5 patches per series), plus +124 test lines and +6 docs lines. The hooks it adds are `memory_tool_call`, `transform_memory_schema`, `transform_memory_block`, `transform_compaction_stub`, and two `pre_tool_call` events, `memory_store_write` and `memory_prompt_read`.

## Install

1. Apply the core seam (above) to your Hermes checkout.
2. Copy the plugin into your user plugin directory (this is the path Hermes scans, `$HERMES_HOME/plugins/<name>/`, default `~/.hermes/plugins/`):

   ```bash
   ./scripts/install.sh            # or: cp -r memory-chain ~/.hermes/plugins/memory-chain
   ```
3. Enable it. Plugins are opt-in, so add it to `~/.hermes/config.yaml`:

   ```yaml
   plugins:
     enabled:
       - memory-chain
   ```

Installing with `hermes plugins install` is **not tested** here. The copy-and-enable path above is what the tests exercise.

## Tests

```bash
git clone https://github.com/NousResearch/hermes-agent && cd hermes-agent
git checkout f737350100313404f09480cca3f860b9ea75bce3
git am /path/to/hermes-memory-chain/core-seam/floor-141876/*.patch
git am /path/to/hermes-memory-chain/core-seam/against-main-plus-memv3-fix/*.patch
pip install -e '.[dev]'
HERMES_AGENT_DIR=$PWD python -m pytest /path/to/hermes-memory-chain/tests -q
```

Measured on one macOS box, Python 3.14, upstream main `f7373501` + `memv3-fix` + the core seam (5 patches) + this plugin (no LLM calls):

| run | result |
|---|---|
| this repo's `tests/` (includes `test_live_dispatch.py`: registry + inline-executor dispatch, `target` absent) | 47 passed |
| 138-test contract (`test_lean_memory_substrate`, `test_memory_chain_docs`, `test_memory_tool`, `test_memory_tool_schema`, `test_compaction_offload`, `test_prompt_surface`), plugin active | 134 passed, 3 failed, 1 skipped (same 3 failures before these changes, see below) |
| core memory + plugin-loader tests, **no plugin** (`test_memory_tool`, `_schema`, `_leak_battery`, `test_memory_hooks`, `test_compaction_offload`, `test_prompt_surface`, `hermes_cli/test_plugins`) | 221 passed, 2 failed, 1 skipped |
| `hermes plugins validate` (`validate_plugin_dir`) on `memory-chain/` | 0 warnings (was 1 warning: 7 catalog-rule-9 private-import notices) |

The 3 contract failures: 2 are `test_prompt_surface` (its child process crashes with `No module named '_sysconfigdata__linux_darwin'` in this uv-built Python 3.14, an environment problem, not the plugin), and 1 is `test_memory_tool_schema::test_each_memory_field_is_advertised_once...`, which asserts `doc` in the static `MEMORY_SCHEMA` (the plugin adds it through the `transform_memory_schema` hook, so it never appears there). The earlier "138 passed" figure was not reproduced here.

`test_without_the_plugin_doc_is_inert_and_core_read_works` asserts core `read` still works with the plugin absent. The CI workflow is at [`ci/ci.yml`](ci/ci.yml) (move it to `.github/workflows/ci.yml`; the token used to open this PR cannot push workflow files). It re-runs this repo's tests against a fresh upstream checkout with the seam applied. See [`PLUGIN.md`](PLUGIN.md) for the run notes.

## Known issues / status

- **Core `_scrub_withheld` prefix floor (xngg1021's catch 3): fixed in core, not here.** A short benign note ending in `...` could be masked when it prefixed a blocked entry. The fix (require `len(head) >= 80`, matching `_locate`'s preview width) is on the core floor branch with a regression test; it ships with the `floor-141876` series, not this plugin.
- Doc writes still run on the host's own store engine (the adapter subclasses the host's store class for them), so `chain_core.py` takes no atomic-write callback; reads, the inventory, gating, schema, block and stub logic are host-independent.
- `hermes plugins install <repo>` is untested. CI (`ci/ci.yml`) is not active yet.

## Credits and inspiration

Thanks to everyone in #143379 who shaped this:

- **[@c0wb0yp0tat0](https://github.com/c0wb0yp0tat0)** for opening and driving the RFC, the read-restore fix ([#141876](https://github.com/NousResearch/hermes-agent/pull/141876)), and measuring the echo-leak family.
- **[@xngg1021](https://github.com/xngg1021)** for the close-out plan (freeze the RFC, keep the floor in core, ship the rest as a standalone plugin) and for the five catches from running `port/v0.1` locally: `target` handling and compaction stubs, the anchor lock window and false orphans, the `_scrub_withheld` prefix floor, built-in telemetry, and the pure-core/adapter split. Fixes for 1, 2, 4 and 5 are in this branch.
- **[@3oltan-seo](https://github.com/3oltan-seo)** for the live field data (the anchor-full symptom) and the field reads that named the write-path echo sites.
- **[@ZacharyThomasStone](https://github.com/ZacharyThomasStone)** for asking that this be grounded in a real failing task, and for the cold reruns that checked the kits for flaws.
- **[@jfugalde](https://github.com/jfugalde)** for hardening the restored `read` in #141876 and measuring the patch before anyone trusted it.
- **[@binhnt92](https://github.com/binhnt92)** for first flagging the `read` gap ([#11548](https://github.com/NousResearch/hermes-agent/pull/11548#issuecomment-4267733115)), which started the digging.

The code builds on prior work by:

- **[@Finn763](https://github.com/Finn763)**: chain-doc design and commits (`aebc4f5541`, `09011cb9c4`, `1a8b4a69f6`), carried as [#116673](https://github.com/NousResearch/hermes-agent/pull/116673).
- **[@alienfrenZyNo1](https://github.com/alienfrenZyNo1)**: memory write plugin hooks, [#55765](https://github.com/NousResearch/hermes-agent/pull/55765).
- **[@Adolanium](https://github.com/Adolanium)**: `post_memory_write` hook placement, [#145000](https://github.com/NousResearch/hermes-agent/pull/145000).
- **[@dlkakbs](https://github.com/dlkakbs)**: one-shot handoff routing, [#5310](https://github.com/NousResearch/hermes-agent/pull/5310).
- Compaction pointer work: [#136551](https://github.com/NousResearch/hermes-agent/pull/136551) ([@100yenadmin](https://github.com/100yenadmin)), [#87326](https://github.com/NousResearch/hermes-agent/pull/87326), [#138428](https://github.com/NousResearch/hermes-agent/pull/138428) and [#160576](https://github.com/NousResearch/hermes-agent/pull/160576) ([@teknium1](https://github.com/teknium1)), [#89998](https://github.com/NousResearch/hermes-agent/pull/89998) ([@nicha16](https://github.com/nicha16)), [#120403](https://github.com/NousResearch/hermes-agent/pull/120403) ([@jonpol01](https://github.com/jonpol01)).

## License

MIT. See [LICENSE](LICENSE).
