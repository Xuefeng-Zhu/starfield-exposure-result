# Exposure run 11 factory

One human dispatch started stages 1 to 4 in Band Desktop room `exposure-run-11`. Four seats followed the factory v2 design: a lead integrates and decides, a builder owns the service, container and runbook, an analyst owns the decision policy and its comparisons, and a verifier seals private black-box checks before product commits and runs `factory-bin/gate.py` on each candidate. No human input followed the dispatch.

## Recreate the team

Configure four distinct Band seats with Codex `gpt-6.3-astra` on `codex-app-server`, approval policy `never` and sandbox `danger-full-access`. Each seat launches through its own wrapper, which passes `-m gpt-6.3-astra` and sets a separate Git identity `<seat>-seat` / `<seat>@band.local`. Mandate files are named after the normalized display names for Gate 1.

| Display name and mandate | Band handle | Effort | Responsibility |
|---|---|---|---|
| [FZ94 Lead R11](mandates/fz94leadr11.md) | `@frankzhu94/fz94-lead-r11` | High | Number clauses, assign files, integrate, confirm seal corrections, check gate and organizer receipts, tag accepted stages and advance phases |
| [FZ94 Builder R11](mandates/fz94builderr11.md) | `@frankzhu94/fz94-builder-r11` | High | Build the service, storage, interface, container, dashboard and RUN.md |
| [FZ94 Analyst R11](mandates/fz94analystr11.md) | `@frankzhu94/fz94-analyst-r11` | High | Implement the reference policy, test one alternative on paired workloads, and independently derive expected numeric values before each seal |
| [FZ94 Verifier R11](mandates/fz94verifierr11.md) | `@frankzhu94/fz94-verifier-r11` | Medium | Reconcile the ledger, agree numeric expectations with the analyst, seal the private suite, run the gate and organizer checks, and issue PASS, BLOCK or a seal correction |

The mandates are run 10's text with only the `Model:` line changed, from `gpt-6.2-sol` to `gpt-6.3-astra`. They start from run 9's factory v2 text and add three generic fixes written by Codex `gpt-6.3-astra`:

1. **Independent derivation before sealing.** Before each seal, the analyst derives every expected numeric value from the specification on its own. The verifier seals only when the two agree, and disagreements are settled against the specification text.
2. **Recovery from a wrong seal.** If a sealed check contradicts the specification, the verifier corrects only that check and re-seals with the evidence posted in the room. The lead confirms it, it is logged as a seal correction rather than a product rejection, and the run continues without counting toward the block limit.
3. **Organizer check before acceptance.** Before any candidate is claimed or accepted, the organizer's own stage check runs as RUN.md and the dispatch describe, in host and isolated modes, and any failure is a defect.

The run 9 lead rules (the dispatch defines all phases; memory recovery by re-reading the room history) are kept. `vocab_check.py` reported 0 hits.

## How a stage advances

For each stage the lead numbers the clauses and assigns files. The verifier and analyst independently derive the expected values, and the verifier commits `seals/stage-N.sha256` before product commits. The builder and analyst commit on branches from the seal. The lead integrates one candidate and the verifier runs the fixed gate, which checks the seal digest, ancestry, frozen earlier stages, ledger coverage and the isolated organizer claim. The verifier also runs the organizer check in host mode. Only the lead tags `accepted-N`.

## Decisions and evidence

| Stage | Seal | Accepted commit | Sealed rows | Held-out mean loss reduction (seats' report) |
|---|---|---|---:|---:|
| 1 | `fba9071` | `fc80cd5` | 21/21 | 48.96% |
| 2 | `1b5c624` | `fdf0cb6` | 30/30 | 54.71% |
| 3 | `4fd646d` | `84d2853` | 37/37 | 66.80% |
| 4 | `68b6f86` | `06f5455` | 46/46 | 63.91% |

- **No product rejections and no seal corrections.** Every nominated candidate passed the gate on its first product review, and each seal file was committed once.
- **Stage 4 infrastructure retry.** The verifier's first stage 4 gate session was terminated with exit 143 (SIGTERM) after 42 passing rows, before any verdict. The service container was still running and had not been killed for memory. The verifier kept the first attempt with an interruption record and retried on the same candidate and seal with fresh seeds in a new evidence directory. The retry passed 46/46, and the host and isolated organizer checks each claimed stage 4 at share 1.0.
- **Preflight work before nomination.** The analyst found a slow stage 3 path with many candidate releases and cut it with exact prefiltering, without changing selection rules. The builder sped up a concurrent late-correction case in stage 4 from about 2.0 s to 37 ms.
- **Known limitations reported by the lead.** The stage 2 dashboard had a broken decorative logo in the verifier's captures, fixed in stages 3 and 4. One stage 3 migration row labels its receiver as stage 2.

Git records one operator commit, four verifier seal commits, four analyst commits, four builder commits and four lead integrations.

## Measured time, tokens and spend

The dispatch arrived at 11:53:33 PST on 16 December 2026. The first seat message was at 11:54:03 and the lead's final report at 13:01:35. **Wall time was 1 h 07 min 32 s** from the first to the last seat message. The lead, builder, analyst and verifier sent 31, 18, 31 and 28 text messages. All seats ran Codex `gpt-6.3-astra` on a ChatGPT subscription with no per-token charge.

| Seat | Input | Cached input | Output | Reasoning | Spend |
|---|---:|---:|---:|---:|---:|
| Lead | 29,722,354 | 29,322,595 | 37,243 | 975 | $0.00 |
| Builder | 39,868,851 | 39,426,122 | 94,478 | 10,979 | $0.00 |
| Analyst | 50,480,720 | 50,070,466 | 75,251 | 11,532 | $0.00 |
| Verifier | 26,103,435 | 25,886,815 | 43,899 | 2,263 | $0.00 |
| **Total** | **146,175,360** | **144,705,998** | **250,871** | **25,749** | **$0.00** |

## Limitations

The seats' held-out loss figures use their own seeds; the independent replay is in the operator's scoring report. The cause of the stage 4 SIGTERM is unknown.
