# How four seats decide what to ship

The person selecting a planner has an incentive to keep looking until it wins. In this factory the Analyst chooses the research direction, the Verifier fixes a separate evaluation before the first product commit, and only the Lead can accept the result. Each decision leaves a record in Band and Git.

## Rebuild the team

Run 28 used Ubuntu 22.04 on an x86-64 AWS c6a.xlarge with four vCPUs and 8 GiB of RAM. Each service container had two CPUs and 3 GiB. Prepare Git, Docker, the official kit with its Python 3.12 environment, and both Chromium and its headless shell. Test a blank browser page inside the seat environment with writable configuration and cache directories.

Start in a new workspace. Place the kit under starfield-buildathon-2026 and initialize a separate empty repository under band-work/result-28. Only import the factory inputs from the first commit. For example, with absolute paths set in SOURCE and RESULT, run the following.

```sh
git init -b main "$RESULT"
git -C "$SOURCE" archive 39c9c3cbe2ceca8f80cf033f26514674893075d0 mandates factory-bin | tar -x -C "$RESULT"
git -C "$RESULT" add mandates factory-bin
git -C "$RESULT" commit -m 'Initialize mandates and verification gate'
```

Create four distinct Band identities in a new room. Run 28 used Band's CLI to create and run the seats through its daemon with the Codex app-server transport over stdio. All used gpt-6.3-astra. Give each its own Git identity, a fresh session and the complete file linked below as standing instructions.

| Seat | Effort | Responsibility |
| --- | --- | --- |
| [FZ94 Lead R28](mandates/fz94leadr28.md) | High | Releases the next specification, integrates branches, reconciles evidence and tags the revision |
| [FZ94 Builder R28](mandates/fz94builderr28.md) | High | Owns the service, UI, packaging and integration exercises |
| [FZ94 Analyst R28](mandates/fz94analystr28.md) | High | Owns policy.py and evaluates alternatives outside the product |
| [FZ94 Verifier R28](mandates/fz94verifierr28.md) | Medium | Creates independent black-box checks, seals them, runs review and posts a verdict |

Use workspace-write, approval never, no web search, no memories and no subagents. Keep other runs and unrelated instructions out. Prepare a separate evidence directory and a private suite directory for the Verifier outside the result tree. Confirm all four participants are present and mention delivery works. Adapt only the handles and installation paths in [the dispatch](DISPATCH.txt) for a reproduction of this task. Send it once. A new problem needs its own dispatch.

## One stage at a time

1. The Lead sends the entire assignment, including inherited specifications, overrides and duties, in numbered messages. Recipients acknowledge the parts. The team works in parallel on drafts and resolves interface disagreements in the room.
2. Before trials or product commits, the Verifier commits a SHA-256 digest of a private executable suite and its ledger of expected observations. The Lead checks it. Builder and Analyst branch from the seal. Checks run serially to reduce resource contention.
3. The Analyst can discard ideas during discovery. Before selection, freeze the candidate versions, controls, sample plan and fallback. Compare on fresh paired scenarios, confirm separately and keep private verification independent. This costs time but makes a lucky discovery run less persuasive.
4. The Lead merges the service and selected policy. Builder checks integration. Verifier receives the requirements again, checks out the exact revision and runs the organizer host check, the gate's isolated check and the sealed suite. A mismatched digest, incomplete ledger, failed check or missing PASS blocks the tag. The Lead compares both reports, revision and seal before tagging. Only then can the next spec open. Copy the accepted folder forward and leave it intact.
5. Retry an infrastructure failure on unchanged code in a new evidence directory. Repair a product defect in a new commit and repeat review. Preserve failed attempts. Stop after three product blocks in one stage, an unresolved blocker or the time limit.

The 180-minute budget targeted acceptance at minutes 18, 40, 75 and 160. The remaining 20 minutes protected review and reporting. Stage 2 overran its target by about three minutes. The team recovered that time in Stage 3.

## A failure the gate caught

At 22:52 UTC the Stage 2 browser check could not start the full Chromium executable. The next attempt encountered a Crashpad write restriction. Each host attempt returned 0.95833, below the team's required 1.0. The Lead held the tag. The Verifier used writable XDG configuration and cache directories and checked a blank page before retrying. The third attempt passed both organizer modes and 110 private observations on the same revision, 642319ac. Search the room for s2-2251c to follow the recovery. No human intervened.

## Results and cost

| Tag | Time from dispatch | Private observations passed | Host / isolated share |
| --- | ---: | ---: | ---: |
| accepted-1 | 14m 57s | 74 / 74 | 1.0 / 1.0 |
| accepted-2 | 42m 59s | 110 / 110 | 1.0 / 1.0 |
| accepted-3 | 71m 47s | 130 / 130 | 1.0 / 1.0 |
| accepted-4 | 151m 35s | 188 / 188 | 1.0 / 1.0 |

The private counts cover cumulative suites with repeated obligations. The digests establish which suites were committed to before implementation. They cannot reproduce the private results by themselves.

The dispatch went out at 22:15:57 UTC on December 19, 2026. The Lead reported at 00:48:29 UTC on December 20, about 152m 33s later. The full room retains all timing information, including pauses. Four sessions used 3,415,592 uncached input tokens, 294,429,703 cached input tokens and 402,556 output tokens. Cache reads were the main cost in tokens. The run occupied about 2.54 VM-hours through the report. The account did not provide a per-run dollar breakdown in the usage export.

## Where evidence runs out

In Stage 4, Bundles averaged 67.80 in selection against 67.675 for Horizon and 67.15 for adapted Balanced. In confirmation it beat Balanced 62.10 to 61.45. The Verifier's separate four quarters averaged 67.35 points, with only one quarter per profile. Bundles lost a constructed case involving a shared companion upgrade, removing 170 units of risk where Balanced removed 180. A cyclic plan with 9,000 upgrades took 800.5 ms of the one-second allowance. Both the narrow advantage and the remaining latency margin warrant caution on new workloads.

## Additional instructions loaded during the run

The four top-level mandate files are the originals. At 22:31:44 UTC during Stage 2 the Builder also read the [frontend app builder](mandates/builder-skills/frontend-app-builder.md) and [frontend testing and debugging](mandates/builder-skills/frontend-testing-debugging.md) skills from OpenAI's build-web-apps 0.1.2 plugin. These two unmodified files are part of the Builder's instructions and were added to the submission after the run. Their SHA-256 digests match the files on the original machine. To reproduce the setup, make the same skills available to the Builder. The dispatch required autonomous work. No person approved an implementation or supplied feedback during the run.
