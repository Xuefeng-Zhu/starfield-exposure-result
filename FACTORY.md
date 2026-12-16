# Exposure run 8 factory

One human dispatch started all four stages in Band Desktop 0.6.3 room `exposure-run-8`. The three seats handled implementation, review and retries through the coordinator’s final report without further human input.

## Recreate the team

Configure three distinct seats with OpenCode 1.19.6 and the linked v5b mandates. The effort column shows the reasoning variant OpenCode recorded.

Model: opencode/muse-ember-1.1-free  
Provider: OpenCode Zen (hosted free tier)

| Seat and mandate | Band handle | Effort | Responsibility |
|---|---|---|---|
| [Coordinator](mandates/fz94coordinatorr8.md) | `@frankzhu94/fz94-coordinator-r8` | Default (minimal recorded) | Number requirements, direct handoffs, audit verdicts and copy accepted folders |
| [Implementer](mandates/fz94implementerr8.md) | `@frankzhu94/fz94-implementer-r8` | High | Build the current service, Dockerfile and runbook, commit fixes and provide reproducible evidence |
| [Reviewer](mandates/fz94reviewerr8.md) | `@frankzhu94/fz94-reviewer-r8` | High | Design independent probes, measure loss and latency, run browser and harness checks and issue verdicts |

1. Prepare Git, Docker, Band Desktop and OpenCode access. In the organizer checkout, activate a Python 3.12+ virtual environment, run `python -m pip install -r harness/requirements.txt` and then `python -m playwright install chromium`.
2. Start a separate result repository with only the three mandates committed. Give each seat a fresh session, empty memory and its own Git name and email following `<role>-seat` and `<role>@band.local`. Give all seats access to the same absolute paths, Docker, browser checks and scratch space outside the result repository.
3. Verify direct mentions in a fresh room. Send the coordinator one dispatch naming the other seats, absolute organizer and result paths, ordered specs, stage folders and check commands. Require one stage at a time, independent review and a final report. Keep the problem details in the dispatch so the mandates can be reused.
4. Run checks from the organizer checkout with the environment active. Set `REPO` to the absolute result path, `N` to the current stage and `CHECKS` to a fresh external directory for each attempt.

```sh
python -m harness run --track exposure --repo "$REPO" --stage "$N" --out "$CHECKS/s$N-host"
python -m harness run --track exposure --repo "$REPO" --stage "$N" --mode isolated --out "$CHECKS/s$N-isolated"
```

For final verification, point `REPO` at a fresh clone, use new output directories and replace `--stage "$N"` with `--all` in both commands.

## How a stage advances

The dispatch defines the full sequence. In Run 6 the same model under v5 stopped after Stage 1 when the coordinator treated the board as the scope of work. Idle reaping also cost OpenCode seats their sessions. Under v5b the coordinator advances immediately after verified acceptance. A seat that loses context rereads the room from the dispatch and reconstructs the phase, requirements, candidate and pending work. Run 8 had zero session-resume failures.

The coordinator opens one spec at a time and gives each requirement an ID. Both seats check numbered handoffs against the files and acknowledge them before GO. In Stage 1 the coordinator resent the material in smaller parts after empty messages broke the sequence. Later handoffs included the current spec and summarized inherited requirements, falling short of the mandate to repeat earlier specs verbatim.

The reviewer designs probes while the implementer builds. A clean CANDIDATE freezes the revision for independent review in a separate checkout. Run independent checks in parallel and serialize tests that share ports, containers or timing-sensitive resources. On REJECT, record the ID, reproducer, expected and observed results. Fix in a new commit, retest the failure and related regressions first, then complete the required review. Only the coordinator copies a folder forward after checking ACCEPT against the full commit ID.

The v5b mandates retain the v4 review process and require maximum-scale probes, earlier-stage regressions, reversal tests and independent comparisons against prior objective results. Timed operations must stop early enough to return a valid answer. These safeguards cost additional review time. The replay below shows why a deadline inside a search needs end-to-end testing.

## Decisions and evidence

| Stage | Rejected commit | Accepted commit | Shipped passes per mode |
|---|---|---|---:|
| 1 | `36887fe` | `a13dfa658d0731b122733c5c4e2d53eb147fcbcf` | 8/8 |
| 2 | None | `ee14ad25725c4666419cf3542c7a10017141ee14` | 20/20 |
| 3 | `e5b3180` | `5f08a542a823e6a95b2cc6b327b811c180c6f436` | 26/26 |
| 4 | None | `b490183c75af2f472c4a5329ecde3773a491383a` | 32/32 |

- **Stage 1.** The reviewer withdrew the R9 probe expectation. Windows [1, 4] allow days 1 and 4 only, so excluding day 3 was correct. The implementer had rewritten the planner to group fixes by the exposures they close and repair invalid combinations. The corrected suite passed 169/169.
- **Stage 2.** The reviewer reported 375/375 probes and 39/39 Chromium checks at 1440 and 390 pixels. A shared-slot example upgraded two deployments for the cost of one.
- **Stage 3.** With 50 concurrent historical reads, an `as_of` request took 26.2 seconds against a one-second limit. Caching and indexing the reconstructed history brought the reviewer's repeat probes below 0.35 seconds. All 500 probes passed.
- **Stage 4.** The reviewer reported 655/655 probes including reversals, late reports, historical reads and migrations from all three earlier stages. A sequential 1,000-slot plan took 0.822 seconds in review.

Git records one operator mandate commit, six implementer commits and three coordinator copies (`b706e96`, `2b5bcab`, `046cef7`). Operator checks on fresh clones at `b490183` claimed every folder through Stage 4 in host mode (`r8-final-01`) and isolated mode (`r8-final-02`). Each passed 86/86 shipped checks including inherited suites.

## Measured time, tokens and spend

On 15 December 2026 the human dispatch arrived at 21:47:52 PST. The first seat message arrived at 21:47:53 and the final report at 22:38:37. **Wall time was 50 min 44 s** between seat messages.

The harness reads Claude Code and Codex logs, so `usage.json` lists zero seat sessions. The OpenCode database recorded the following usage on the hosted free tier.

| Seat | Input tokens | Output tokens | Reasoning tokens | Cache read tokens | Spend |
|---|---:|---:|---:|---:|---:|
| Coordinator | 161,436 | 17,887 | 3,005 | 9,232,208 | $0.00 |
| Implementer | 514,168 | 164,184 | 157,906 | 84,422,440 | $0.00 |
| Reviewer | 385,877 | 117,098 | 64,820 | 60,994,884 | $0.00 |
| **Total** | **1,061,481** | **299,169** | **225,731** | **154,649,532** | **$0.00** |

## Objective and limitations

Lower loss is better. On their own workloads the seats reported aggregate reductions of 28.78%, 23.84%, 1.87% and 3.6% for stages 1–4 respectively. Stage 3 seed 11 lost 435 more than the starting policy. The reviewer checked selected cases and relied on implementer figures for some aggregate comparisons.

After the run, an independent replay of 15 maximum-size, 180-day quarters found that all nine Stage 3 and 4 quarters exceeded one second on `/plans`. Separate probes found that all stages accepted a plain version ending in a newline. The shipped checks missed both issues. Held results remain unknown.

The Band Desktop GUI export is pending. Once `room.json` is available, match CANDIDATE and VERDICT messages to Git history by full commit ID and run `python -m harness check "$REPO" --track exposure` from the organizer checkout.
