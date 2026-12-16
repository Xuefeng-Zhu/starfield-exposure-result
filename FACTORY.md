# Exposure run 5 factory

One human dispatch started all four stages in Band Desktop 0.6.3 room `exposure-run-5`. The three seats handled implementation, review and retries through the coordinator’s final report without further human input.

## Recreate the team

Configure three distinct Band seats with Codex `gpt-6.3-astra`, `codex-app-server`, approval policy `never` and sandbox `danger-full-access`. Use a dedicated environment for this unattended setup. The v5a mandates retain the v4 rules with Codex headers. Each session’s `turn_context` confirmed the effort below.

| Display name and mandate | Band handle | Effort | Responsibility |
|---|---|---|---|
| [FZ94 Coordinator R5](mandates/fz94coordinatorr5.md) | `@frankzhu94/fz94-coordinator-r5` | High | Number requirements, direct handoffs, audit verdicts and copy accepted folders |
| [FZ94 Implementer R5](mandates/fz94implementerr5.md) | `@frankzhu94/fz94-implementer-r5` | High | Build the service, Dockerfile and runbook, commit fixes and supply evidence |
| [FZ94 Reviewer R5](mandates/fz94reviewerr5.md) | `@frankzhu94/fz94-reviewer-r5` | Medium | Design independent probes, measure loss and latency, run browser and harness checks and issue verdicts |

The operator committed the mandates as `<role>.md` in `d584fda`. The links point to the filenames used after the operator’s wrap-up rename to match the normalized display names for Gate 1.

1. Prepare Git, Docker, Band Desktop and authenticated Codex access. In the organizer checkout, activate a Python 3.12+ virtual environment, run `python -m pip install -r harness/requirements.txt` and then `python -m playwright install chromium`.
2. Start a separate result repository with only the three mandates committed. Give each seat a fresh session, empty memory and its own Git name and email following `<role>-seat` and `<role>@band.local`. Give all seats access to the same absolute paths, Docker, browser checks and scratch space outside the result repository.
3. Verify direct mentions in a fresh room. Send the coordinator one dispatch naming the other seats, absolute organizer and result paths, ordered specs, stage folders and check commands. Require one stage at a time, independent review and a final report. Keep the problem details in the dispatch so the mandates can be reused.
4. Run checks from the organizer checkout with the environment active. Set `REPO` to the absolute result path, `N` to the current stage and `CHECKS` to a fresh external directory for each attempt.

```sh
python -m harness run --track exposure --repo "$REPO" --stage "$N" --out "$CHECKS/s$N-host"
python -m harness run --track exposure --repo "$REPO" --stage "$N" --mode isolated --out "$CHECKS/s$N-isolated"
```

For final verification, point `REPO` at a fresh clone, use new output directories and replace `--stage "$N"` with `--all` in both commands.

## How a stage advances

The coordinator sends both seats the task, verbatim current and inherited requirements, numbered acceptance criteria and prior regressions. Both seats compare the handoff with the files and acknowledge every part before the coordinator sends `GO`. Repeating the specs uses context but gives both seats the same criteria. The v5a mandates limit repetition of unchanged paths and hashes.

The reviewer designs probes while the implementer builds. The implementer submits one clean `CANDIDATE` with the phase, full commit ID and reproducible evidence, then stops editing. In a separate checkout the reviewer spot-checks that evidence and runs independent load tests. Independent checks can run in parallel. Checks sharing ports, containers, output paths or timing-sensitive resources run sequentially.

To catch expensive failures early, the reviewer starts with short probes at maximum scale and concurrency and measures latency. A failure triggers an immediate `REJECT` with the requirement ID, reproducer and expected and actual results. The coordinator adds the case to the regression list. The implementer fixes it in a new commit. The reviewer reruns affected checks and related regressions first, then performs a full recheck before acceptance.

The coordinator audits the evidence and requires an `ACCEPT` for the exact candidate commit before freezing the folder and opening the next stage. Only the coordinator copies the accepted tree forward.

The implementer and reviewer compare loss against the starting policy on the same full workloads. Private reviewer seeds provide a second check. The planner ranks upgrades by net risk removed and time to the next window, groups shared targets and searches compatible upgrades when dependencies conflict. Saving plan replies in the journal avoids repeating those searches on restart, but makes validation of imported decisions essential.

## Decisions and evidence

| Stage | Rejected commit | Accepted commit | Shipped passes per mode |
|---|---|---|---:|
| 1 | `ed85678` | `30c94eae230ba66ccba0a1321521f41411a97b99` | 8/8 |
| 2 | None | `8c64f0a3ce02bfd17ba970e0b86e8cbc880886cc` | 20/20 |
| 3 | `8804bf4` | `9a52a1184f976bc218c1a1298aabf272ee5a7b4b` | 26/26 |
| 4 | None | `b91446041b8cb8da0d3b69ff766d224137c7ae3f` | 32/32 |

- **Stage 1.** The host harness failed readiness (R33-1). `/health` returned HTTP 200 with `{"ready":true}`. The fix returned the expected `{"status":"ok"}`. Review confirmed startup and forced restart, then passed all 33 criteria.
- **Stage 2.** All 59 criteria passed. Review tested migration separately from a fresh restore and exercised the dashboard at 360 and 1440 pixels.
- **Stage 3.** The reviewer replaced a day-1 upgrade in an exported plan with `null` and recomputed the checksum (R30/R73-4). Import returned 204 and overwrote live state. The fix validates saved plans against the pre-plan fleet before replacement. All 12 invalid cases then returned 422 and preserved state. All 80 criteria passed. A parallel run on seed 702 peaked at 1.570 seconds. A separate run peaked at 0.323 seconds. The cause remains uncertain.
- **Stage 4.** Review passed 108 criteria including seven regressions. The reviewer reran affected probes serially after two Docker address mix-ups. At 50 clients, 14,710 calls peaked at 0.309 seconds for ordinary requests. A separate dense history took 8.752 seconds to import against a 10-second limit and 8.196 seconds to restart.

Git records one operator mandate commit, 21 implementer commits and three coordinator copies (`5e589ac`, `511d4b9`, `6e7dc40`). The operator’s final fresh clones at `b914460` claimed each folder’s own stage through stage 4 in host (`r5-final-01`) and isolated (`r5-final-02`) modes. Each passed 86/86 shipped checks.

## Measured time, tokens and spend

On 15 December 2026 the human dispatch arrived at 20:58:44 PST. The first seat message arrived at 21:01:20 and the coordinator’s final report at 23:13:18. **Wall time was 2 h 11 min 58 s** from first seat message to final report. The coordinator, implementer and reviewer sent 62, 10 and 10 text messages respectively.

Band session IDs identify the three Codex sessions. The coordinator session ran from 20:58:46 to 23:13:41 PST. Cached input and reasoning are subsets of input and output respectively. The ChatGPT subscription incurred no per-token charge.

| Seat | Input | Cached input | Output | Reasoning | Incremental spend |
|---|---:|---:|---:|---:|---:|
| Coordinator | 22,411,594 | 22,009,962 | 45,319 | 1,243 | $0.00 |
| Implementer | 56,022,078 | 55,299,231 | 138,406 | 17,210 | $0.00 |
| Reviewer | 43,980,310 | 43,365,451 | 80,467 | 2,747 | $0.00 |
| **Total** | **122,413,982** | **120,674,644** | **264,192** | **21,200** | **$0.00** |

The harness [usage report](usage.json) records 1,739,338 uncached input tokens separately from cache reads across the three sessions.

## Objective and limitations

Lower loss is better. The seats reported reductions against the starting policy on 11 shared 180-day workloads and one private reviewer seed per stage. Shared percentages compare summed losses within each stage.

| Stage | Shared seeds | Shared reduction | Private seed | Private reduction |
|---|---|---:|---|---:|
| 1 | 501–502 | 62.17% | 86179 | 54.06% |
| 2 | 601–602 | 67.36% | 77819 | 69.78% |
| 3 | 701–703 | 74.86% | 73841 | 60.06% |
| 4 | 801–804 | 69.14% | 84637 | 73.85% |

These comparisons do not establish held performance. Dependency searches can be expensive. Checksums detect corruption but cannot authenticate a history. A post-run probe found that every stage accepted a recomputed export with a newline inside a saved request key and replaced live state.

The full Band GUI export is pending. Once downloaded, include the unchanged `room.json`, match `CANDIDATE` and `VERDICT` messages to Git history by full commit ID and run `python -m harness check "$REPO" --track exposure` from the organizer checkout.
