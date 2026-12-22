# Run 39 factory evidence

> Codex compiled these notes for local review. The participant must write the final factory account, including their own design rationale and spend disclosure.

## Four seats in one room

Band CLI and the Band daemon ran four independent Codex seats in one dedicated AWS workspace. Each used `gpt-6.3-astra`. The [dispatch](DISPATCH.txt) assigned the stages in order. The room records one human text message and 203 agent text messages.

| Seat | Effort | Original commits after setup | Ownership |
| --- | --- | ---: | --- |
| [Lead](mandates/fz94leadr39.md) | High | 4 | Hand over complete specifications, schedule machine access, integrate and tag |
| [Builder](mandates/fz94builderr39.md) | High | 6 | HTTP service, journal, dashboard, migration and counterexamples |
| [Analyst](mandates/fz94analystr39.md) | High | 4 | Compare policies, register the selection and confirm the winner |
| [Verifier](mandates/fz94verifierr39.md) | Medium | 4 | Seal independent checks and review a clean candidate in both modes |

The Builder also consulted the [frontend implementation](mandates/builder-skills/frontend-app-builder.md) and [testing](mandates/builder-skills/frontend-testing-debugging.md) skills during Stage 2. Their file hashes match the original machine.

## Setup and acceptance

The starting commit `7b74409d59c8a27a94c45168b5d217945109ac12` contains only the four mandates and the [gate](factory-bin/gate.py). To inspect the starting materials, run `git ls-tree -r 7b74409`. To reproduce the setup, use a new workspace, separate result repository and fresh Band room with four distinct identities. Place the [organizer kit](https://github.com/band-ai/starfield-buildathon-2026/tree/eaa253c6a54a2c5bb65bc094519f5508f76f1979) alongside the result repository. Install the kit dependencies, Chromium and Docker. Replace paths and handles in the dispatch for the new environment. Send the task once.

Each stage opened with a numbered brief including inherited specifications. The Lead sent the full brief again for independent review. The Verifier committed a [suite digest](seals/) before the authors committed their changes. The gate checks the candidate, seal and observations. The Lead required a matching Verifier message and both host and isolated reports at full share before tagging a stage. Infrastructure retries keep the same product commit. A product correction requires a new commit and renewed review.

## Where review changed the evidence

The [Builder corrected a Stage 4 comparison](room.json#L36625) after noticing that the early trial used expired freezes. The corrected setup restored both daily windows before the day-one decision and delivered the late scan on day two. This keeps future information out of the first decision. The [Analyst reported a tie](room.json#L40638) at 310.6 points across selection cases. Caution won by its minimum paired improvement of 0.9 points versus 0.8. Only Caution moved on to confirmation. The [independent review](room.json#L44196) recorded 73.725 on four separate quarters. These four cases differ from the fixed public benchmark.

The [Lead reported](room.json#L44518) a process exception. Stage 1 registration was frozen before scoring, but the Lead acknowledged it about 12 seconds after launch. The Lead checked the frozen hashes and required confirmation before later launches. The report also flags potentially expensive dependency search and ambiguous feedback when scans arrive late.

## Time and model usage

The final acceptance took 147m 47s of the 180-minute budget. The [usage report](usage.json) counts four sessions, 2,986,317 fresh input tokens, 303,223,863 cached input tokens and 380,335 output tokens. That totals 306,590,515 tokens including cache reads. The report contains no per-run currency charge. Any dollar amount requires separate billing evidence.
