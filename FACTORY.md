# How Run 39 decided when to retry a patch

Four Codex agents built and reviewed four versions of Exposure in one Band room. The Analyst owned the planner, the Builder owned the service that fed it observations, and the Verifier tested the service independently. The Lead controlled the clock and the release tags.

That division helped catch a mistake in Stage 4. An analysis treated the date on a scan as the date the planner learned about it. The service already recorded both dates. Once the Builder explained the distinction, the Analyst could rerun the experiment without changing the API.

| Question | Evidence |
| --- | --- |
| What did the human supply? | [Original task](DISPATCH.txt) and [only human text in Band](room.json#L98) |
| What information could the planner use? | [Lead’s objection](room.json#L37958), [Builder’s ordering rule](room.json#L38100) and [corrected analysis](room.json#L38574) |
| How did the team break a tie? | [Registered methods](room.json#L40138), [decision](room.json#L40638) and [confirmation](room.json#L40841) |
| Did the chosen planner reach the running service? | [Policy hash](room.json#L40841), [restart comparison](room.json#L42844) and [independent verdict](room.json#L44196) |
| What did the run consume? | [Final report](room.json#L44518) and [session totals](usage.json) |

## Who makes each decision

Each seat had a separate Band identity, Git author and Codex session. All four used `gpt-6.3-astra`. Effort refers to the Codex setting. The linked mandates contain the standing instructions.

| Seat | Effort | Owns | Decision reserved for another seat |
| --- | --- | --- | --- |
| [FZ94 Lead R39](mandates/fz94leadr39.md) | High | Handoffs, scheduling, integration, evidence checks and tags | The Analyst chooses which methods to investigate. |
| [FZ94 Builder R39](mandates/fz94builderr39.md) | High | Service, journal, migrations, dashboard, container and independent counterexamples | The Analyst owns the planner. The Verifier judges the integrated service. |
| [FZ94 Analyst R39](mandates/fz94analystr39.md) | High | `policy.py`, paired experiments, candidate selection and fallback | The Verifier controls unseen cases. Only the Lead can accept a revision. |
| [FZ94 Verifier R39](mandates/fz94verifierr39.md) | Medium | Independent reference, sealed tests, organizer checks and a PASS or BLOCK verdict | The authors repair the product. The Verifier tests it through its public interface. |

The Builder had to produce a case that could change the Analyst’s decision. The Analyst had to explain where two policies diverged and follow the consequences through the remaining days. The Lead protected uninterrupted research time by scheduling test windows. These choices made responsibilities visible, at the cost of repeated handoffs and waits for the shared machine.

## A comparison that used tomorrow’s information

A missing scan can mean that an upgrade succeeded and its report is late. It can also mean that several deployments on one team could not execute their plans. Retrying immediately spends capacity in the first case. Waiting can prolong exposure in the second.

The following exchange took place on December 22, 2026. Times are UTC.

| Time | What changed |
| --- | --- |
| [11:14:18](room.json#L36625) | The Builder corrected an HTTP experiment that used expired freezes. Both maintenance windows now opened before the decision. The late scan arrived the next day. |
| [11:21:57](room.json#L37781) | The Analyst reported how often later scans showed progress after a group of deployments went quiet. |
| [11:22:13](room.json#L37958) | The Lead found that a backdated scan could remove a deployment from that group even if the report had not arrived at decision time. The Lead kept the first figures for retrospective analysis only. |
| [11:22:30](room.json#L38100) | The Builder identified the sequence number of each plan. A scan could inform a decision only if the service recorded it before that plan, even when the dates tied. |
| [11:29:04](room.json#L38574) | The Analyst repeated the grouping using only reports available at each decision. In the interrupted simulation, 81 team-days met the silence condition. The later match rate rose from 28.7% at one day to 90.8% at four days. |

In a separate decision experiment in that [same message](room.json#L38574), switching policy for one day saved 154,503 loss units in a standard quarter. In an interrupted quarter it cost 513,963 units because the planner gave up a shared library retry. Those are two individual simulations. Their losses depend on the fleet.

The [shipped policy](stage-4/policy.py#L188) looks for progress in scans that follow an attempt. It discounts unresolved retries, but restores priority when several deployments stall together or the pattern repeats. The planner can change what it recommends. Only a scan changes recorded package versions.

## From a specification to a release

1. **Open one stage.** The Lead reads that stage’s specification and simulator after tagging the previous stage. Send the task, current and inherited requirements, changes, paths, duties, commands and deadlines in numbered mentions. In Stage 4, the [first](room.json#L29010) and [last](room.json#L29490) parts went to all three seats. The [Verifier](room.json#L29909), [Analyst](room.json#L30296) and [Builder](room.json#L30520) each confirmed receipt. Resend missing parts before proceeding.
2. **Agree on the interface.** The two authors define inputs and timing, then propose a case where choices should differ. The Lead and Verifier independently list obligations. The Analyst and Verifier derive fixed expectations separately and reconcile differences against the specification.
3. **Commit to the review.** The Verifier packages an independent suite and ledger, commits only the digest and [announces the seal](room.json#L33601). The [Lead confirms it](room.json#L33821) before trials or product commits. Both authors start from that revision. Copy the previous stage forward and keep earlier directories unchanged.
4. **Schedule checks.** Draft in parallel. One seat at a time has the machine for measurements. The Lead sets the next owner and deadline. After the [first timed comparison](room.json#L36239), the Lead [revised the handoff time](room.json#L36443). Each owner explicitly releases the machine.
5. **Choose the default.** Keep discovery, selection, confirmation and independent review inputs separate. Follow the promotion rule below. The Analyst supplies the chosen implementation, hash, measurements and reproduction steps.
6. **Check the merged service.** The Lead merged Builder `8a0a461c` and Analyst `3c553da0` into `927a75ba` after seal `4ab1a5ef`. The [Builder](room.json#L42844) compared the service with the selected method across four profiles, forced stops on day 44 and checked replies after restart. All 360 plans, 33,688 upgrades and four losses matched.
7. **Review the exact commit.** The Lead [sent the full brief again](room.json#L43090). The Verifier [confirmed all seven parts](room.json#L43686), ran the checks and [returned the verdict](room.json#L44196). The Lead checked the reports and [created the tag](room.json#L44328). Only the Lead may tag.

## How Caution won a tie

The [dispatch](DISPATCH.txt) defines the reference as the stage’s specified starting policy. The incumbent is the previous accepted default with the minimum changes needed for compliance. Before selection, register those controls and one or two distinct challengers, their hashes and ordering, the sample plan, time limit and fallback. Compare them on the same fresh starting quarters. Let the simulations diverge as the policies choose different upgrades.

A challenger must beat both controls on mean clipped score, save loss on average against the reference using signed percentages, and lose no more than five points to the incumbent on any pair. Use every active profile and at least three quarters. An incomplete comparison bars promotion. An invalid or late formal trial scores zero and disqualifies that method.

| Stage 4 method | Total score across four selection quarters | Smallest gain over incumbent |
| --- | ---: | ---: |
| Incumbent | 299.3 | Baseline |
| Caution | 310.6 | +0.9 |
| Responsive | 310.6 | +0.8 |

The [Lead checked eight hashes](room.json#L40353) before the formal run. The [registered tie rule](room.json#L40638) favored the higher minimum paired gain, then registration order. Only Caution advanced. It beat the incumbent by at least [1.7 points](room.json#L40841) on two fresh confirmation quarters, standard and staggered. The team could neither retune it nor try the runner-up after confirmation.

The [Verifier’s independent HTTP comparison](room.json#L44196) scored 71.7 standard, 78.4 shared, 72.3 staggered and 72.5 interrupted. Their mean was 73.725. One quarter per profile gives limited evidence about future fleets. The organizer’s hidden score is unknown. Search over dependency combinations can still grow exponentially. The Builder measured a dense plan at 533 ms under the one-second response limit.

## What stops a release

The Verifier runs the organizer’s host check against a clean clone. Independently, the [gate](factory-bin/gate.py) verifies the seal and product history, requires unchanged earlier stages, runs the private suite on a detached clone and compares every observation with its ledger ID. It checks that the clone remains clean, then runs the isolated organizer check. A successful gate alone cannot establish that the host check passed.

Both commands must exit zero. The Lead matches the revision, track, mode, completed state, implementation stage, claimed stage and share of 1.0 in both reports. The stage, revision, seal, digest and count in `gate/passed.json` must agree with the evidence and the Verifier’s PASS. Preserve all attempts.

| Failure | Required response |
| --- | --- |
| Wrong result or service timeout | Record the clause, expected and observed behavior and a reproduction without private inputs. Commit a repair and repeat the entire review with fresh private inputs. Stop at three product blocks in one stage, an unresolved blocker or the time limit. |
| Weak policy | Fall back to the incumbent if it completed valid pairs with positive mean signed selection savings. Otherwise use the reference. Commit replacements and repeat review. Independent review requires positive mean signed savings or exact parity for a declared reference fallback. |
| Incorrect sealed assertion | Preserve the old history. Document the conflicting clause, correct that assertion on pre-product history, reseal, reapply identical product trees and repeat review. |
| Infrastructure failure | Fix the environment and rerun unchanged code and seal in a new attempt directory. |

The team reported no product rejections. It did record a [Stage 1 timing exception](room.json#L44518). The Analyst froze registration before scoring, but the Lead’s [acknowledgment](room.json#L7834) followed launch by about 12 seconds. The Lead checked the frozen hashes and required explicit confirmation before later launches.

## Time and model use

The clock started with the [only human text](room.json#L98) at 09:52:00 UTC. The final tag preceded the 160-minute target by 12m 13s. The [final report](room.json#L44518) arrived at 12:20:41 UTC, 148m 41s after dispatch. The schedule left the 20-minute reserve intact.

| Tag | Time from dispatch, approximately | Default | Private observations |
| --- | ---: | --- | ---: |
| [accepted-1](room.json#L9988) | 16m 33s | frozen_sparse | [66/66](room.json#L9843) |
| [accepted-2](room.json#L17734) | 38m 14s | target | [157/157](room.json#L17613) |
| [accepted-3](room.json#L28962) | 69m 07s | anticipate | [203/203](room.json#L28830) |
| [accepted-4](room.json#L44328) | 147m 47s | caution | [319/319](room.json#L44196) |

The Stage 4 Analyst spent [426.91 seconds on 22 formal trials](room.json#L40841). The independent review took [480 seconds](room.json#L44196). The two seven-part handoffs made receipt auditable, but they also repeated earlier specifications. The usage report cannot isolate the cost of those messages.

| Token category | Four Codex sessions combined |
| --- | ---: |
| Uncached input | 2,986,317 |
| Cache reads | 303,223,863 |
| Cache writes | 0 |
| Output | 380,335 |
| **Total** | **306,590,515** |

[Usage](usage.json) records model consumption. Cache reads account for 98.9% of the total. The export does not include an attributable dollar charge for these sessions.

## Set up a fresh run

Use a dedicated Linux host with Docker and separate working directories for the service, evaluation and private review.
Limit each service container to two CPUs and 3 GiB. Prepare Git, Docker, Band CLI, Codex and the official kit with its Python 3.12 virtual environment.
Install full Chromium and its headless shell. Test a blank launch with writable `XDG_CONFIG_HOME` and `XDG_CACHE_HOME` inside the seat environment.

Start in a fresh workspace containing the kit at `starfield-buildathon-2026`.
Set `SOURCE` to the absolute path of this submission clone. Use an empty result path and a configured setup Git identity. Use the [kit revision from this run](https://github.com/band-ai/starfield-buildathon-2026/tree/eaa253c6a54a2c5bb65bc094519f5508f76f1979).
Import only the original four mandates and gate from the setup commit.

```sh
KIT="$PWD/starfield-buildathon-2026"
PYTHON="$KIT/.venv/bin/python"
RESULT="$PWD/band-work/result-39"
EVIDENCE="$PWD/band-work/checks/r39"
PRIVATE="$PWD/band-work/r39-verifier-private"
mkdir -p "$EVIDENCE" "$PRIVATE"
git init -b main "$RESULT"
git -C "$SOURCE" archive 7b74409d59c8a27a94c45168b5d217945109ac12 mandates factory-bin | tar -x -C "$RESULT"
git -C "$RESULT" add mandates factory-bin
git -C "$RESULT" commit -m 'Initialize mandates and verification gate'
```

The published `main` merge commit has the Run 39 evidence commit `ca06934` as its first parent and the previous Run 28 `main` commit `98bb8aa` as its second parent. The tags `r28/accepted-1` through `r28/accepted-4` point to the Run 28 stages, and Run 39 starts at root commit `7b74409d`.

Restrict `PRIVATE` to the Verifier. Keep evidence, workloads and research tools outside the result.
Give each seat a fresh session, its own Git identity and the full mandate linked above.
Run 39 used the Band CLI and daemon with Codex app-server over stdio.
Use `workspace-write` with approval set to `never`. Disable web search, memories and subagents. Exclude prior runs and unrelated instructions.

### Additional Builder instructions

Make both [frontend app builder](mandates/builder-skills/frontend-app-builder.md) and
[frontend testing and debugging](mandates/builder-skills/frontend-testing-debugging.md) available to the Builder outside the initial result tree.
At [10:09:23 UTC on December 22](room.json#L11157), during Stage 2, the Builder read both from OpenAI’s `build-web-apps` plugin version 0.1.2.
Packaging commit `3f76764` added the two files after the run. The repository contains no comparison showing that the SHA-256 digests of the submitted copies match those of the originals on the run machine.
The four original seat files remain unchanged.

### Start the room and prepare review

Create a new Band room with all four identities. Verify that addressed messages and replies reach each seat.
Change the handles and absolute paths in [DISPATCH.txt](DISPATCH.txt) to match the installation.
Send it once to the Lead. The other seats wait for assignments. The dispatch requires autonomous decisions throughout.

For each stage the Verifier builds a private Python zipapp containing `__main__.py` and `ledger.json`.
Map unique IDs to nonempty clause descriptions. Commit the archive’s hexadecimal SHA-256 plus a newline as `seals/stage-N.sha256`.
The gate passes the executable a detached clone, stage number and existing evidence directory.
Write logs and `rows.json` there. Each ledger ID needs a boolean `pass` and an `observed` string describing actual behaviour and the evidence path.
Exit nonzero on failure and leave the clone clean.

For review set `N` to the stage number, `SHA` and `SEAL` to the full candidate and seal commit IDs, `SUITE` to the absolute private archive path
and `ATTEMPT` to a new name. Keep the candidate reachable from a result branch. Run these commands serially and record both exit statuses.

```sh
cd "$KIT"
HOST_CLONE="$PRIVATE/host-$ATTEMPT"
OUT="$EVIDENCE/$N/$SHA/$ATTEMPT"
git clone --no-checkout --no-local "$RESULT" "$HOST_CLONE"
git -C "$HOST_CLONE" checkout --detach "$SHA"
"$PYTHON" -m harness run --track exposure --repo "$HOST_CLONE" --stage "$N" --mode host --out "$OUT/host"
host_status=$?
"$PYTHON" "$RESULT/factory-bin/gate.py" --repo "$RESULT" --kit "$KIT" --stage "$N" --track exposure \
  --revision "$SHA" --seal "$SEAL" --suite "$SUITE" --out "$OUT/gate"
gate_status=$?
printf 'host=%s gate=%s\n' "$host_status" "$gate_status"
```

Apply the acceptance checks above. For the organizer’s published checks, the [README](README.md) gives the organizer commands that work without a private archive.

## Reuse on a different project

Keep the mandates, separate authorship and review, explicit receipts, precommitted checks and revision-specific verdicts.
Write a new dispatch defining the product, decision interface, baseline, representative inputs, promotion rule, resource limits and deadlines.
Replace Exposure’s quarters and loss calculation with measurements meaningful to that project. Build a new private ledger from its requirements.
The gate assumes stages 1 through 4, `stage-N` directories, `accepted-N` tags and the organizer’s isolated report fields.
Change those assumptions and the host command together if the new project uses a different release or test format.
