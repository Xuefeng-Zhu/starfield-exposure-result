# Exposure run 10 factory

One human dispatch started stages 1 to 4 in Band Desktop room `exposure-run-10`. Four seats followed the factory v2 design: a lead integrates and decides, a builder owns the service, container and runbook, an analyst owns the decision policy and its comparisons, and a verifier seals private black-box checks before product commits and runs `factory-bin/gate.py` on each candidate. No human input followed the dispatch.

## Recreate the team

Configure four distinct Band seats with Codex `gpt-6.2-sol` on `codex-app-server`, approval policy `never` and sandbox `danger-full-access`. Each seat launches through its own wrapper, which passes `-m gpt-6.2-sol` and sets a separate Git identity `<seat>-seat` / `<seat>@band.local`. Mandate files are named after the normalized display names for Gate 1.

| Display name and mandate | Band handle | Effort | Responsibility |
|---|---|---|---|
| [FZ94 Lead R10](mandates/fz94leadr10.md) | `@frankzhu94/fz94-lead-r10` | High | Number clauses, assign files, integrate, confirm seal corrections, check gate and organizer receipts, tag accepted stages and advance phases |
| [FZ94 Builder R10](mandates/fz94builderr10.md) | `@frankzhu94/fz94-builder-r10` | High | Build the service, storage, interface, container, dashboard and RUN.md |
| [FZ94 Analyst R10](mandates/fz94analystr10.md) | `@frankzhu94/fz94-analyst-r10` | High | Implement the reference policy, test one alternative on paired workloads, and independently derive expected numeric values before each seal |
| [FZ94 Verifier R10](mandates/fz94verifierr10.md) | `@frankzhu94/fz94-verifier-r10` | Medium | Reconcile the ledger, agree numeric expectations with the analyst, seal the private suite, run the gate and organizer checks, and issue PASS, BLOCK or a seal correction |

The mandates start from run 9's factory v2 text and add three generic fixes written by Codex `gpt-6.3-astra`:

1. **Independent derivation before sealing.** Before each seal, the analyst derives every expected numeric value from the specification on its own. The verifier seals only when the two agree, and disagreements are settled against the specification text.
2. **Recovery from a wrong seal.** If a sealed check contradicts the specification, the verifier corrects only that check and re-seals with the evidence posted in the room. The lead confirms it, it is logged as a seal correction rather than a product rejection, and the run continues without counting toward the block limit.
3. **Organizer check before acceptance.** Before any candidate is claimed or accepted, the organizer's own stage check runs as RUN.md and the dispatch describe, in host and isolated modes, and any failure is a defect.

The run 9 lead rules (the dispatch defines all phases; memory recovery by re-reading the room history) are kept. `vocab_check.py` reported 0 hits.

## How a stage advances

For each stage the lead numbers the clauses and assigns files. The verifier and analyst independently derive the expected values, and the verifier commits `seals/stage-N.sha256` before product commits. The builder and analyst commit on branches from the seal. The lead integrates one candidate and the verifier runs the fixed gate, which checks the seal digest, ancestry, frozen earlier stages, ledger coverage and the isolated organizer claim. The verifier also runs the organizer check in host mode. Only the lead tags `accepted-N`.

## Decisions and evidence

| Stage | Seal | Accepted commit | Sealed rows | Held-out mean loss reduction (seats' report) |
|---|---|---|---:|---:|
| 1 | `8c2c6b6` | `da1a074` | 49/49 | 49.34% |
| 2 | `c8081ff` | `19e64a0` | 88/88 | 52.83% |
| 3 | `78be2de` | `3cc4edd` | 111/111 | 57.88% |
| 4 | `56c5468`, corrected `cd88240` | `9cd99d0` | 138/138 | 57.38% |

- **No product rejections.** Every nominated candidate passed the gate on its first product review.
- **Stage 2 infrastructure retry.** The verifier's first stage 2 gate invocation was terminated with exit 143 by the command runner. It was retried on the same SHA and seal in a new evidence directory and passed.
- **Stage 4 seal correction.** The first stage 4 candidate `81b734a` hit seven inherited stage 3 probe rows that rejected the `null` amendment and withdrawal fields that stage 4 requires (stage 4 specification lines 30–31). The original gate exited 1 with 131/138 rows, while the organizer host check claimed stage 4. The verifier corrected only the client adapter for those four probes and re-sealed at `cd88240`. The lead confirmed the correction. Both authors replayed their unchanged commits onto the corrected seal, and the replacement candidate `9cd99d0` has a stage 4 tree byte-identical to `81b734a`. It passed 138/138 with both organizer modes claiming stage 4. The first candidate is kept on branch `stage-4-original-seal`.
- **Preflight defects fixed before nomination.** The builder found a full-volume import over 30 s in stage 1 and slow historical reads in stages 3 and 4, and fixed them before candidates were nominated.
- **Tightest margin.** The stage 4 mixed full-volume import took 9.338 s against a 10 s limit, as reported by the lead.

Git records one operator commit, five verifier commits (four seals and one seal correction), five analyst commits, six builder commits and five lead integrations.

## Measured time, tokens and spend

The dispatch arrived at 00:43:47 PST on 16 December 2026. The first seat message was at 00:44:08 and the lead's final report at 02:41:12. **Wall time was 1 h 57 min 04 s** from the first to the last seat message. The lead, builder, analyst and verifier sent 67, 32, 41 and 30 text messages. All seats ran Codex `gpt-6.2-sol` on a ChatGPT subscription with no per-token charge.

| Seat | Input | Cached input | Output | Reasoning | Spend |
|---|---:|---:|---:|---:|---:|
| Lead | 62,853,979 | 62,483,259 | 83,281 | 18,315 | $0.00 |
| Builder | 100,633,951 | 99,980,806 | 222,013 | 78,474 | $0.00 |
| Analyst | 115,125,308 | 114,566,695 | 158,738 | 71,644 | $0.00 |
| Verifier | 67,823,804 | 67,477,583 | 120,237 | 23,376 | $0.00 |
| **Total** | **346,437,042** | **344,508,343** | **584,269** | **191,809** | **$0.00** |

## Limitations

`room.json` still needs the GUI export. The seats' held-out loss figures use their own seeds; the independent replay is in the operator's scoring report.
