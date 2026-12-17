# Run 12 — operator notes

Deploy only the contents of [seed](seed/) to a **fresh** result repository. Keep this document, the dispatch template, past runs and their data outside the seats' working directories and memory. No run has been launched.

## Setup

Use four fresh Band sessions and separate Git identities. The proposed names follow run 11. Verify the handles resolve and select real Band mentions in the [single dispatch](DISPATCH.txt) before sending. The role names in the mandates refer to the corresponding roster members. Use the actual display names when naming mandate files.

| Proposed display name | Standing instructions | Codex model | Effort |
|---|---|---|---|
| FZ94 Lead R12 | [Lead](seed/mandates/fz94leadr12.md) | gpt-6.3-astra | high |
| FZ94 Builder R12 | [Builder](seed/mandates/fz94builderr12.md) | gpt-6.3-astra | high |
| FZ94 Analyst R12 | [Analyst](seed/mandates/fz94analystr12.md) | gpt-6.3-astra | high |
| FZ94 Verifier R12 | [Verifier](seed/mandates/fz94verifierr12.md) | gpt-6.3-astra | medium |

1. On a dedicated host, confirm the dispatch paths, a working organizer environment with Python 3.12+, Docker, Chromium, space for evidence and no competing load tests. Provide access to a shared Git history and independent author work areas. Isolate the verifier's private directory. Test reciprocal mentions and runtime startup in a separate practice room.
2. Commit just the four mandate files and the unchanged [gate](seed/factory-bin/gate.py) before dispatch. Record that SHA. Match runtime settings to the headers. Disable inherited instructions, skills and memory from prior sessions. If additional standing instructions are used, disclose them as the [guide](https://github.com/band-ai/starfield-buildathon-2026/blob/eaa253c6a54a2c5bb65bc094519f5508f76f1979/docs/participant-guide.md#your-mandates-must-be-generic) requires.
3. Use the dispatch as one message after resolving handles and paths. The environment paths are those of the prior Linux runs. Leave the room autonomous through its final report.
4. After closure, export the full room unchanged and collect usage, per-seat effort and timing. Archive the Git history and tags separately for this run, e.g. a private Git bundle including all refs. Preserve the sealed zipapps, digests, evidence and failed attempts privately. A digest alone cannot reproduce the gate. Keep credentials and private workloads out of publication. Validate the final submission on a clean clone with the organizer's offline and isolated checks.

## Why these instructions

Run 11 already considered time until the next opportunity, shared actions and feasibility. Run 03 also estimated how urgency evolves, including the likelihood and age of a still-unconfirmed event and how much waiting crosses a deadline. It compared releases on net benefit after residual or new costs, tried lower-ranked feasible options, grouped compatible actions and revisited the remaining budget. These are hypotheses about the performance difference. The earlier replay compared whole implementations, so it cannot isolate the effect of any one choice.

The analyst now has room for two competing ideas and a paired comparison with one change removed. The analyst must derive the method from the current specification. The mandates contain no old weights, product names, code, workload seeds or prescribed solver. Independent verification protects against a favorable mean that hides penalties, dropped cases or invalid outputs. The signed promotion metric is an internal experiment rule, separate from the organizer's clipped score. A valid reference can still ship.

The builder and verifier separately exercise refusals after circumstances change, boundary syntax, restoration and the full resulting state. This addresses failures seen even in submissions that passed the shipped checks. The lead preserves the four-seat overlap and a fixed nomination cutoff. The two-alternative limit, three private pairs per stage and one maximum-size pair are proposed operating choices. Their runtime and benefit remain unmeasured.

### What made run 11 faster than 05

Both ran Astra. Run 05 used one implementer, required complete acknowledgement before the coordinator's GO, and sent two revisions back for readiness and restore defects. Run 11 used two authors and concurrent verification preparation. It passed first product review in every phase, with an interrupted Stage 4 gate retried. Its 250,871 output tokens were only 5.0% below run 05's 264,192. Throughput, machine load and verification workloads were not controlled.

| Elapsed interval from room text | 05 | 11 | Time saved |
|---|---:|---:|---:|
| Stage start to first review request, summed | 86m 16s | 50m 30s | 35m 46s |
| First to last review request per stage, summed | 12m 38s | 0m | 12m 38s |
| Final review request to positive verdict, summed | 29m 25s | 15m 13s | 14m 13s |
| Last verdict to final report | 3m 38s | 1m 49s | 1m 49s |
| Total | 2h 11m 58s | 1h 07m 32s | 1h 04m 26s |

Stage 1 starts at the first agent text. Each next interval starts at the preceding positive verdict. The first row therefore includes handoffs, integration and other work before review. The second includes failed review and repair. Durations are rounded independently. Stages 3 and 4 together account for 54m 23s of the gap. These intervals establish where time passed. They cannot identify the causal contribution of parallelism alone.

Sources include the archived [05 room](https://github.com/Xuefeng-Zhu/starfield-exposure-result/blob/cddb0b3891b7a6feda2b89d5128ba61f0b22ba2d/room.json), [11 room](https://github.com/Xuefeng-Zhu/starfield-exposure-result/blob/c8cc3d804cbe3d9694561b132fb2a785114626e2/room.json), [03 planner](https://github.com/Xuefeng-Zhu/starfield-exposure-result/blob/6e197608f2a474f444a439f5ef0aa858a1192bd9/stage-4/planner.py) and [11 policy](https://github.com/Xuefeng-Zhu/starfield-exposure-result/blob/c8cc3d804cbe3d9694561b132fb2a785114626e2/stage-4/policy.py).
