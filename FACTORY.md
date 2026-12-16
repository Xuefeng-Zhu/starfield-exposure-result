# Exposure run 3 factory

One human dispatch started all four stages in a single Band Desktop room. The seats made the implementation and review decisions through the final report. The dispatch was the only human input.

## Recreate the team

Configure three distinct Codex seats with model `gpt-6.3-astra` and effort `high`. Use the linked file as each seat’s standing instructions. The filenames match the room display names.

| Display name and mandate | Band handle | Responsibility |
|---|---|---|
| [coordinator](mandates/coordinator.md) | `@frankzhu94/fz94-coordinator-r3` | Number requirements, direct handoffs, verify verdicts and copy accepted folders |
| [implementer](mandates/implementer.md) | `@frankzhu94/fz94-implementer-r3` | Write the current service, Dockerfile and runbook, measure performance and commit changes |
| [reviewer](mandates/reviewer.md) | `@frankzhu94/fz94-reviewer-r3` | Design independent probes, run checks in a clean checkout and issue verdicts |

1. Prepare a Linux host with Git, Docker, Band Desktop and authenticated Codex access. In the organizer checkout create a Python 3.12+ virtual environment, activate it, install `harness/requirements.txt` and run `python -m playwright install chromium`.
2. Initialize a separate Git repository with only the three mandates committed. Give each seat a fresh session with empty memory, its own Git identity and the same absolute result path. Prepare unattended permissions for Git, Docker, browser checks and external scratch space. Keep credentials outside the repository.
3. Add all three seats to a fresh room. Verify direct mentions work before the run. Send the coordinator one dispatch naming the other seats, absolute result and organizer paths, ordered spec paths, stage layout and check commands. Require sequential access to specs and simulators, independent review and a final report. Leave decisions to the seats.
4. From the organizer checkout with the environment active, use the following pattern. Set `REPO` to the absolute result path, `CHECKS` to an external output directory and `N` to the current stage. Give each retry fresh output paths.

```sh
python -m harness run --track exposure --repo "$REPO" --stage "$N" --out "$CHECKS/s$N-host"
python -m harness run --track exposure --repo "$REPO" --stage "$N" --mode isolated --out "$CHECKS/s$N-isolated"
```

For final verification point `REPO` at a fresh clone and replace `--stage "$N"` with `--all` in both commands, using new output paths. After packaging the full Band download and usage report, run `python -m harness check "$REPO" --track exposure`.

## How a stage advances

The coordinator sends both seats numbered messages containing the task, verbatim current and inherited specs, a cumulative list of requirements by ID and previous regressions. Both seats compare the text with the files and acknowledge coverage before GO. Repeating the specs costs context but gives both seats the same acceptance criteria.

The reviewer designs probes while the implementer builds. Checks run one at a time to limit timing interference. A clean `CANDIDATE` freezes edits and transfers testing to the reviewer. The reviewer builds from the runbook, runs both modes and tests cases including crash recovery, migration, load and dashboard behavior at 375 and 1440 pixels. Probe files stay outside the result repository.

A rejection goes back with a reproducer, requirement ID and expected result. The implementer commits a fix and the reviewer retests the new revision, including prior failures. Only a matching full-SHA ACCEPT lets the coordinator freeze the folder, open the next spec and copy the accepted tree forward. This serial review delayed later stages. Stages 3 and 4 took about 113 and 104 minutes, exceeding the 60-minute target for fixes and verification. The coordinator reported no waivers.

## Decisions and evidence

| Stage | Rejected | Accepted commit | Shipped passes per mode |
|---|---|---|---:|
| 1 | `dcfdeea` | `9200b739345e74ef3a50ccb5363c4a4d66f0831b` | 8/8 |
| 2 | None | `0a45c6e07b5937593208d7bf219c8e13596e0244` | 20/20 |
| 3 | `80e97fc` | `af39b154ae15ca420ad6fdcfe5aac345df079f39` | 26/26 |
| 4 | None | `c2e42de4904a3f6d6b2be4d158762056d495f25b` | 32/32 |

- **Stage 1.** The wrong health response stopped both harness runs. Retrying a keyed 404 after the advisory appeared changed state, and concentrated plans took up to 4.23 seconds against a one-second limit. The implementer corrected readiness, journaled refusals and scored merged intervals. The 404 survived restart and import. Retested plans took 183 and 278 ms.
- **Stage 3.** All 26 shipped checks passed, but the reviewer found plans taking 1.327–1.607 seconds when newer releases required an absent package. Filtering impossible targets before ranking preserved the expected 300, 300 and zero upgrades across three requests. Retests peaked at about 264 ms.
- **Remaining uncertainty.** One stage 3 chain import timed out locally. Five local repeats and three independent imports met the ten-second limit. The cause remains unknown. The dependency search has no demonstrated polynomial time bound.

Git records 31 implementer commits and three coordinator copies after the initial mandates. Final host and isolated runs (`r3-final-01` and `r3-final-02`) each claimed all four stages and passed 86/86 required cases. The coordinator’s offline check still lacked the two root documents and full room export at report time.

## Measured time, cost and loss

On 15 December 2026 the first seat text arrived at 14:35:54 PST and the coordinator posted the final report at 19:17:43 PST. **Wall time was approximately 4 h 41 min 49 s.** The earlier dispatch and system events are excluded.

The ChatGPT subscription covered all three Codex sessions with no per-token charge. Cached input and reasoning are subsets of input and output respectively.

| Seat | Input | Cached input | Output | Reasoning |
|---|---:|---:|---:|---:|
| Coordinator | 21,165,707 | 20,611,139 | 46,343 | 1,300 |
| Implementer | 71,237,808 | 70,204,434 | 163,345 | 16,792 |
| Reviewer | 66,817,609 | 65,962,928 | 147,008 | 11,208 |
| **Total** | **159,221,124** | **156,778,501** | **356,696** | **29,300** |

These are cumulative Codex session counters. The harness reports 2,442,623 uncached input tokens in `usage.json`, plus 156,778,501 cache reads, zero cache writes and 356,696 output tokens.

The reviewer compared each accepted service with an independent implementation of its starting policy on identical 180-day quarters. All 15 passed audit and reduced loss. Averaging the percentage reduction per quarter gives the following local estimates, including reviewer-only inputs.

| Stage | Quarters | Mean loss reduction |
|---|---:|---:|
| 1 | 3 | 58.53% |
| 2 | 3 | 64.02% |
| 3 | 4 | 74.87% |
| 4 | 5 | 73.27% |

Weighting stages by 10%, 20%, 30% and 40% gives **70.42%** raw improvement. The room report aggregates loss before computing percentages, so its figures differ. Official scoring depends on held workloads and checks.
