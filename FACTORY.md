# FACTORY.md

Three OpenCode seats in one Band room built four stages in about 20 minutes of seat activity, on a free-tier model. This file says how to stand the factory up, why it is shaped this way, what it cost, how it caught bad work, and what went wrong.

## Seats

| Seat (display name) | Band handle | Harness | Model | Provider | Git identity |
|---|---|---|---|---|---|
| coordinator | @frankzhu94/fz94-coordinator-r | OpenCode 1.19.6 | opencode/muse-ember-1.1-free | OpenCode Zen (hosted, free tier) | coordinator-seat <coordinator@band.local> |
| implementer | @frankzhu94/fz94-implementer-r | OpenCode 1.19.6 | opencode/muse-ember-1.1-free | OpenCode Zen (hosted, free tier) | implementer-seat <implementer@band.local> |
| reviewer | @frankzhu94/fz94-reviewer-r | OpenCode 1.19.6 | opencode/muse-ember-1.1-free | OpenCode Zen (hosted, free tier) | reviewer-seat <reviewer@band.local> |

All three run the same model; no reasoning-effort setting was applied (the OpenCode default was used). The model is hosted, so there was no local model load competing with checks.

- **Coordinator** owns the phase loop. It turns requirements into a numbered ledger, hands work to the other seats in parallel, routes candidates for review and rejects back for fixes, and writes the final report. It writes no product code.
- **Implementer** owns the product code, its build file and run instructions in the assigned folder.
- **Reviewer** owns independent verification: it designs probes from the requirements before it sees code, checks out exact commits, runs the supplied checks one at a time in host and isolated mode, reads diffs, and issues verdicts.

The mandates in `mandates/` are the seats' only standing instructions. They are stored in Band as each seat's owner instructions, linked live to those files. They say how the factory works and name nothing about the task.

## How to stand it up (Band Desktop 0.6.3, Linux, OpenCode transport)

1. Install OpenCode and Band Desktop and sign in to Band. The free-tier model needs no key.
2. Make the result repository (empty, `git init -b main`), put the three mandate files in `mandates/`, and make one operator commit of them.
3. Make one small launcher script per seat. It only exports that seat's `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL` and `OPENCODE_DISABLE_EXTERNAL_SKILLS=1`, then runs `opencode "$@"`. It carries no instructions.
4. Create each seat with the Band CLI. Display names and handles are unique across the whole Band account, and every seat needs its own `--session`:

   `band agent create --name <seat> --handle <handle> --session <seat>-r-scope --transport opencode --cwd <absolute result repo> --runtime-model opencode/muse-ember-1.1-free --runtime-approval approve-all --spawn-command <launcher> --spawn-arg acp --git-author-name <seat>-seat --git-author-email <seat>@band.local --instructions-file <result repo>/mandates/<seat>.md`

   The OpenCode transport accepts approval policies ask, approve-all and deny-all. approve-all is the equivalent of "allow automatically". **Pass `--spawn-arg acp`** when you use a custom launcher (see the startup failure below).
5. Create a room with the three seats and the human owner, send one dispatch to the coordinator (naming the spec files, the result repository and how the reviewer runs the checks), then send nothing else.

## Design choices and what they cost

- **One room, one repository, phases in order.** The coordinator opens one phase's requirements at a time, freezes an accepted folder, copies it forward and extends the copy. Cost: no work on later stages while earlier ones are in review.
- **Parallel handoffs.** The implementer builds while the reviewer designs probes from the requirements alone. Both get the complete task in the message, never a pointer to an earlier message. This kept all three seats busy; each stage took one to five minutes.
- **Exact-commit protocol.** Candidates, review requests and verdicts all carry the full commit. The reviewer confirms a clean tree at that commit before running anything. This is what made the reject-and-retry loop reliable (below).
- **Reviewer probes beyond the shipped checks.** The reviewer wrote its own probe scripts for each stage (in scratch space, outside the repository) covering behaviour the supplied checks do not exercise.
- **Isolated mode for every phase's final check**, because that is how stages are graded.
- **No human input after the dispatch.** The seats never asked a question. The cost is that a mis-launched seat stays silent (see below).

## Measured run (room `exposure-run`)

- Dispatch sent 11:34:35 PST. First seat message 11:48:51 PST. Last seat message 12:08:56 PST. **Delivery time (first to last seat message): about 20 minutes.** The coordinator's final report says about 34 minutes; that counts from the dispatch and includes the startup failure below.
- Phase outcomes (all accepted on exact commits, host and isolated checks both passing):

| Phase | Accepted commit | Candidates | Rejects |
|---|---|---|---|
| 1 | 5b66670421d5193363b1e2e4513f9e6cce697cf6 | 3 | 2 |
| 2 | 9a41d121120e4a0baee639bf4717f6cd7231225b | 1 | 0 |
| 3 | 12524e7224df9acc4b7dd19007494a39b4f83964 | 3 | 2 |
| 4 | 3b99bb15c0783f5668ada96d9b23b2fbebfc5224 | 4 | 3 |

- Room messages from the seats (text): coordinator 88, reviewer 46, implementer 39. The implementer made all 16 code commits; the reviewer made none and the coordinator made none.
- **Tokens and spend per seat** (OpenCode session store for this room only; cost is $0.00 because the free tier reports none; "active" is first to last activity of the room session):

| Seat | Input | Output | Reasoning | Cache read | Cost | Active |
|---|---|---|---|---|---|---|
| coordinator | 145,104 | 23,064 | 1,836 | 14,185,808 | $0.00 | 11:48:37 to 12:08:58 PST (~20 min) |
| implementer | 230,242 | 68,153 | 18,462 | 31,695,124 | $0.00 | 11:48:39 to 12:08:53 PST (~20 min) |
| reviewer | 194,737 | 40,935 | 5,230 | 24,218,780 | $0.00 | 11:48:41 to 12:08:53 PST (~20 min) |

  `usage.json` is empty: `harness usage` reads only Claude Code and Codex logs, and the seats are on OpenCode. The table above comes from OpenCode's own database. Total across seats: 570,083 input, 132,152 output, 25,528 reasoning tokens.
- Hardware: an 8-vCPU, 15 GB Linux VM that also ran the checks. Checks were run one at a time. Docker was started by hand on this VM; one VM setting had to be changed so containers on the same bridge can talk (see below).

## Shipped-check results

Run after the band finished, from the organizer checkout, one run at a time.

- Isolated mode (`--all --mode isolated`, output `checks/final-01`): stage-1/ claims stage 1, stage-2/ claims stage 2, stage-3/ claims stage 3, stage-4/ claims stage 4, each "on the shipped checks".
- Host mode (`--all`, output `checks/final-host-01`): the same four lines.

The shipped checks are only a small part of the judged suite; these lines are directional.

## How the factory catches and recovers from bad work

The reviewer rejects only on a failing requirement it can show with evidence, and the coordinator advances only on an ACCEPT for the current exact commit. The real rejects in this run:

1. **Phase 1, two rejects.** The first two candidates returned the wrong body from the health endpoint, so the supplied checks aborted at the health gate in both modes. The reviewer showed expected versus observed, the file and line, and the report path. The implementer's first reply re-sent the same commit without the fix; the reviewer and coordinator both noticed that the commit was unchanged and the coordinator told the implementer to fix and commit again. Third candidate accepted.
2. **Phase 3, two rejects.** The reviewer's as-of reads probe (a requirement the shipped checks only sample) found first that exposure opening day and fix-by day were one day early, then, after that fix, that the deployment snapshot picked the earliest scan instead of the latest one on or before the day. Each was fixed in the next candidate. Third candidate accepted.
3. **Phase 4, three rejects.** The first candidate crashed plan generation with an unhandled error; the second candidate still had it, because the fix was in the working tree and not in the commit (the reviewer diffed the commits and said so). The third showed that one day's plan upgraded the same package on the same deployment twice. The fourth candidate fixed that and was accepted.

Stale and crossed messages (the same candidate re-sent, verdicts crossing with new candidates) were handled by naming the exact commit each time. The mandates say to ignore stale or duplicate messages.

## What went wrong, honestly

- **The seats did not start for about 14 minutes.** I (the operator) created the seats with a custom launcher script as the launch command but did not pass the launch argument that puts OpenCode into its protocol mode. Band started plain OpenCode, the 30-second handshake timed out, and the dispatch stayed buffered with no seat reply. I found it from the daemon log, fixed the seat launch settings (`--spawn-arg acp`) and restarted the three runtimes; the buffered dispatch was then delivered. I sent no second message and changed no mandate or instruction. This is why dispatch (11:34:35) and first seat message (11:48:51) are 14 minutes apart.
- **Unrequested status messages to the human.** The coordinator and the implementer each sent one status message mentioning the human, although the coordinator's mandate says to address the human only in the final report. The implementer's mandate has no such line. Neither asked for anything.
- **The coordinator's final report overstates elapsed time** (34 minutes instead of about 20), because it counts from the dispatch. It also reports spend as "not measurable"; the figures above come from the OpenCode database.
- **Host setup for isolated checks.** On this VM, isolated checks failed with a health timeout until bridge traffic filtering was turned off (`net.bridge.bridge-nf-call-iptables=0`); this was an environment fault, found in the practice run, not a code fault.
- **Practice runs.** Two rehearsals on an unscored practice track preceded this run, in separate rooms and repositories. The first showed the coordinator reading all later requirement files at the start and sending status pings; the mandates were changed (generic wording only) and the second rehearsal was clean. Seat sessions are per room, so this run's seats started with no memory of the rehearsals.
- Known limitations are in the coordinator's final report in `room.json`: untested ambiguities in the specs, and no proof that the plans reach the lowest possible quarter loss.
