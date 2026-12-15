# FACTORY.md: three-seat band, toy rehearsal run 1

## Seats

| Seat (display name) | Band handle | Harness | Model | Git identity |
|---|---|---|---|---|
| coordinator | @frankzhu94/fz94-coordinator | OpenCode 1.19.6 | opencode/muse-ember-1.1-free (OpenCode Zen free tier) | coordinator-seat <coordinator@band.local> |
| implementer | @frankzhu94/fz94-implementer | OpenCode 1.19.6 | opencode/muse-ember-1.1-free | implementer-seat <implementer@band.local> |
| reviewer | @frankzhu94/fz94-reviewer | OpenCode 1.19.6 | opencode/muse-ember-1.1-free | reviewer-seat <reviewer@band.local> |

Ownership: the coordinator writes no product code and runs the phase loop and the ledger; the implementer owns the product folder, its build file and run instructions; the reviewer owns independent verification and never edits product code. The mandates in `mandates/` are the only standing instructions (stored as each seat's owner instructions in Band).

## How to stand it up (Band Desktop 0.6.3 on Linux, OpenCode transport)

1. Install OpenCode and Band Desktop; sign in to Band. `opencode/muse-ember-1.1-free` works anonymously.
2. Create each seat with the Band CLI (every seat needs its own `--session`, and handles are globally unique so a prefix was needed):
   `band agent create --name <seat> --handle fz94-<seat> --session <seat>-scope --transport opencode --cwd <absolute result repo> --runtime-model opencode/muse-ember-1.1-free --runtime-approval approve-all --spawn-command <wrapper> --git-author-name <seat>-seat --git-author-email <seat>@band.local --instructions-file <result repo>/mandates/<seat>.md`
   The OpenCode transport accepts approval policies ask, approve-all and deny-all (approve-all is "allow automatically").
3. Per-seat git identity: each seat's spawn command is a small wrapper script that only exports GIT_AUTHOR_NAME, GIT_AUTHOR_EMAIL, GIT_COMMITTER_NAME and GIT_COMMITTER_EMAIL and OPENCODE_DISABLE_EXTERNAL_SKILLS=1, then execs opencode with the original arguments. It carries no instructions. Verified in a scratch room: each seat ran `git var GIT_AUTHOR_IDENT` and reported its own identity.
4. Create a room with the three seats and the human owner, send one dispatch to the coordinator, then send nothing else.

## Design choices and costs

- One room, one result repository for all phases. Each accepted phase folder is frozen and copied forward as the next start.
- The coordinator hands off the implementer and the reviewer in parallel: the implementer builds while the reviewer designs probes from the requirements alone. This kept all three seats busy and made each phase about 2 to 8 minutes.
- Handoffs, candidates and verdicts name the exact full commit; the reviewer checks out that commit, confirms a clean tree, runs the supplied checks one at a time plus its own probes, and reads the diff for frozen-folder writes.
- Cost: the model is free, so spend is $0.00. Time and tokens are below.

## Measured run (rehearsal room toy-rehearsal-1)

- Dispatch: 2026-12-15 10:50:39 PST. First seat message 10:50:51. Last seat message (final report) 11:05:05 PST. Wall time from first to last seat message: about 14 min 14 s.
- Phase results (all ACCEPT first time, no REJECT rounds): phase 1 9763ebb12f042252d016dedd1b731448280c0edd, phase 2 97f651569c8720ce8d6346278443746478c85529, phase 3 f076b317cd0edae2da36ea66366b6efcea2cc65b, phase 4 ba42e290771f3b4b613ca0848e0e92afc4a2648b.
- Tokens per seat (OpenCode session statistics for this room, free tier cost $0.00):

| Seat | Input | Output | Reasoning | Cache read |
|---|---|---|---|---|
| coordinator | 52,977 | 8,796 | 430 | 1,248,488 |
| implementer | 44,787 | 8,299 | 755 | 1,869,340 |
| reviewer | 90,253 | 22,313 | 1,390 | 4,414,980 |

- Hardware: all seats are hosted-model calls (no local model); the harness checks ran on the same 8-vCPU, 15 GB Linux box.
- `harness usage` does not see OpenCode, so the figures above come from OpenCode's own session store.

## How the factory catches bad work

The reviewer verifies each candidate commit independently (clean checkout, supplied checks, own probes, diff review for hard-coded answers or frozen-folder writes) and the coordinator advances only on an ACCEPT for that exact commit. In this run nothing was rejected, so the rejection path was not exercised.

## What went wrong or was found in rehearsal

- The coordinator printed all four requirement files in its first minute (before phase 1 started), although the dispatch said they open one at a time. Implementer and reviewer read each requirement only when its phase opened. Recommended mandate fix (not applied in this run): a coordinator reads each phase's requirement source only when that phase opens, and never prints or counts later ones to plan.
- Isolated-mode harness runs failed with a health timeout during the run. Cause was the host box, not the candidates: bridge traffic between containers was dropped (net.bridge.bridge-nf-call-iptables=1 with a FORWARD DROP policy). After setting that sysctl to 0 all four stages claim their stage in both host and isolated mode.
- Band handles are global: the bare handles coordinator, implementer and reviewer were taken, so seats use fz94- prefixed handles while the display names stay coordinator, implementer and reviewer (mandate files are matched to display names).
