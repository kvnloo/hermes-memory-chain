# hermes-memory-chain

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) memory plugin: `@doc:` chain docs, a memory prompt block, and compaction stubs that carry provenance pointers (which doc to re-read, and how) instead of a fixed recency window.

> **Status:** early. The plugin port onto current Hermes main is in progress. It needs a small core change (memory hook bus + store-level write veto, about 62 lines) that is being proposed upstream. Until that lands, it only runs on Hermes with that patch applied.

## Where this came from

This plugin came out of the memory RFC discussion in **[NousResearch/hermes-agent#143379](https://github.com/NousResearch/hermes-agent/issues/143379)**. The thread agreed on a split: the safety floor (restoring memory `read` and sanitising write-path echoes) goes into Hermes core, and the opt-in doc-chain behaviour ships as its own plugin. This repo is that plugin.

## Credits and inspiration

Thanks to everyone in #143379 who shaped this:

- **[@c0wb0yp0tat0](https://github.com/c0wb0yp0tat0)** for opening and driving the RFC, the read-restore fix ([#141876](https://github.com/NousResearch/hermes-agent/pull/141876)), and measuring the echo-leak family.
- **[@xngg1021](https://github.com/xngg1021)** for the close-out plan: freeze the RFC, keep the floor in core, ship the rest as a standalone plugin.
- **[@3oltan-seo](https://github.com/3oltan-seo)** for the live field data (the anchor-full symptom) and the field reads that named the write-path echo sites.
- **[@ZacharyThomasStone](https://github.com/ZacharyThomasStone)** for asking that this be grounded in a real failing task, and for the cold reruns that checked the kits for flaws.
- **[@jfugalde](https://github.com/jfugalde)** for hardening the restored `read` in #141876 and measuring the patch before anyone trusted it.

The code builds on prior work by:

- **[@Finn763](https://github.com/Finn763)**: chain-doc design and commits (`aebc4f5541`, `09011cb9c4`, `1a8b4a69f6`), carried as [#116673](https://github.com/NousResearch/hermes-agent/pull/116673).
- **[@alienfrenZyNo1](https://github.com/alienfrenZyNo1)**: memory write plugin hooks, [#55765](https://github.com/NousResearch/hermes-agent/pull/55765).
- **[@Adolanium](https://github.com/Adolanium)**: `post_memory_write` hook placement, [#145000](https://github.com/NousResearch/hermes-agent/pull/145000).
- **[@dlkakbs](https://github.com/dlkakbs)**: one-shot handoff routing, [#5310](https://github.com/NousResearch/hermes-agent/pull/5310).
- Compaction pointer work: [#136551](https://github.com/NousResearch/hermes-agent/pull/136551) ([@100yenadmin](https://github.com/100yenadmin)), [#87326](https://github.com/NousResearch/hermes-agent/pull/87326), [#138428](https://github.com/NousResearch/hermes-agent/pull/138428) and [#160576](https://github.com/NousResearch/hermes-agent/pull/160576) ([@teknium1](https://github.com/teknium1)), [#89998](https://github.com/NousResearch/hermes-agent/pull/89998) ([@nicha16](https://github.com/nicha16)), [#120403](https://github.com/NousResearch/hermes-agent/pull/120403) ([@jonpol01](https://github.com/jonpol01)).

## License

MIT. See [LICENSE](LICENSE).
