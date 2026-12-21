# How Run 28 chose and checked an Exposure planner

Four Codex seats took Exposure through four accepted stages in 151m 35s.
The Analyst could try new planners until the research cutoff. The Verifier had to commit to a separate test before either author committed code.
The Lead alone could tag a revision. That distinction mattered in Stage 2, when the private checks passed twice while the host browser failed to start.

| Question | Where to look |
| --- | --- |
| What did the human supply? | [Dispatch text](DISPATCH.txt) and [delivery in Band](room.json#L96) |
| How was the test fixed in advance? | [Stage 4 seal announcement](room.json#L33098), [digest](seals/stage-4.sha256) and [gate implementation](factory-bin/gate.py) |
| Why did a passing gate leave Stage 2 open? | [Two host reports](room.json#L19072) and [verdict on the third attempt](room.json#L19447) |
| Did the selected planner reach the service? | [Analyst’s handoff](room.json#L43047), [Builder’s integration results](room.json#L44309) and [Lead’s hash and tag checks](room.json#L45552) |
| What did the run deliver and consume? | [Final report](room.json#L45696), [service guide](README.md) and [session totals](usage.json) |

## Who makes each decision

Each seat had its own Band handle, Git author and Codex session. All ran `gpt-6.3-astra`.
The links give the complete standing instructions. Effort is the Codex setting.

| Seat | Effort | Responsible for | Outside its authority |
| --- | --- | --- | --- |
| [FZ94 Lead R28](mandates/fz94leadr28.md) | High | Release specifications, schedule checks, merge work, reconcile reports and create tags | Choose the Analyst’s method or waive a failed check |
| [FZ94 Builder R28](mandates/fz94builderr28.md) | High | HTTP service, persistence, dashboard, container, runbook and integrated tests | Change the Analyst’s component, see private cases or approve the build |
| [FZ94 Analyst R28](mandates/fz94analystr28.md) | High | `policy.py`, external evaluation, candidate selection and fallback | Tune against confirmation or private results, or accept the revision |
| [FZ94 Verifier R28](mandates/fz94verifierr28.md) | Medium | Independent reference, sealed black-box tests, organizer runs and PASS or BLOCK | Read or edit product source, or excuse a missing observation |

Splitting the two author roles let the Builder work on recovery and the UI while the Analyst explored policy changes.
It also created an interface to check. A winning function in a simulator could still receive different data through HTTP.
The Verifier tested the default service from outside, and the Lead compared the delivered policy hash with the Analyst’s version.
The separation came from assignments and access to evidence. The run provides no comparison of models or effort settings.

## From a specification to a tag

1. **Open one stage.** The Lead reads the permitted specification and simulator only after the previous tag.
   Send the task, inherited text, overrides, duties, paths, commands and UTC deadlines in numbered Band mentions.
   Mark the last part. Require addressed replies listing the parts received and resend gaps.
   See the [start](room.json#L9807) and [end](room.json#L10127) of the Stage 2 assignment and the replies from
   [Builder](room.json#L10498), [Analyst](room.json#L10602) and [Verifier](room.json#L10682).
2. **Agree on behaviour.** Builder and Analyst define the inputs, timing, output and an example that distinguishes decisions.
   Lead and Verifier enumerate obligations independently. Analyst and Verifier derive fixed expectations separately and resolve differences from the specification.
   The [Stage 2 additions](room.json#L11069) included replay after a yank, migration of old replies and dashboard transitions.
3. **Seal the checks.** Draft in parallel. Before trials or any current-stage product commit, including a copy of the previous stage,
   the Verifier commits just the private suite’s SHA-256 digest. The [Lead confirms the commit and digest](room.json#L12448).
   Both authors branch from that commit. Copy the last accepted directory into the new stage, leaving earlier directories unchanged.
4. **Share the machine.** The Lead grants one seat at a time a check window with a deadline and next owner.
   Builder exercises the first runnable version and supplies a case that could disprove the Analyst’s assumptions.
   Analyst times a comparison, estimates the remaining work and explores alternatives. Each seat explicitly releases the machine.
5. **Choose a default.** Freeze the methods and evaluation plan, score fresh paired quarters and confirm the winner once.
   Each author commits only their files and sends the Lead the full revision, evidence, risks and reproduction instructions.
6. **Integrate.** The Lead merges the two branches and freezes one reachable commit.
   In Stage 4 the Builder [acknowledged all seven parts](room.json#L43597), then [compared plans and losses before and after restart](room.json#L44309).
   The merge `a02a7347` joins Builder `5cd5ad3` and Analyst `6bf712a` on seal `3e68318`.
7. **Repeat the brief for review.** The Lead sends the full requirements and nomination again.
   The Verifier [acknowledges receipt](room.json#L44811), checks the exact revision and returns a single [verdict with evidence](room.json#L45372).
   The Lead reconciles it with the reports before tagging. A repair requires another full handoff and review.

## What can stop a release, in order

1. **Discovery can rule out a method.** A [late Stage 3 response](room.json#L25673) led the Analyst to exclude an experimental companion bonus,
   limit speculative compatibility work and add the slow case to preflight. The final compatibility check stayed exact.
2. **Selection can refuse promotion.** Keep discovery, selection, confirmation and private inputs disjoint.
   Register the reference, minimally adapted prior default, one or two challengers, hashes, order, samples, cutoff and fallback
   [before formal scoring](room.json#L42087). Pair methods on the same starting quarters and audit each outcome as decisions diverge.
   Cover every active profile and at least three quarters. An incomplete comparison cannot promote a challenger.
   Require a higher mean clipped score than both controls, positive mean signed savings against reference and no pair more than five points below the incumbent.
   Confirm only the winner on fresh standard and weakest-profile cases under the same thresholds. No retuning or second-place attempt.
3. **Integration can expose a different default.** Follow `RUN.md` from a clean checkout. Compare actual decisions, plan hashes and losses with the registered method.
   Check fallback separately. Exercise prior data, concurrent retries, abrupt restart and the required browser states at 375 and 1280 px.
4. **Host review can fail independently.** The Verifier runs the organizer’s host check in a separate clean clone.
   Record its exit and report even when the private checks succeed. The Python gate does not inspect the host report.
5. **The gate checks history, then behaviour.** It verifies full commit IDs, seal ancestry, the digest at both commits and the history of every change to the stage.
   Earlier accepted tags must be ancestors with unchanged stage trees. The gate runs the private executable on a detached clone,
   requires exactly the ledger IDs with true results and nonempty observations, and checks the checkout stayed clean.
   It then runs the isolated organizer check and writes `passed.json` only after the report matches.
6. **Acceptance requires agreement.** Both commands must exit zero. Match `host/report.json` and `gate/official/report.json` to the same revision,
   Exposure track, respective modes, completed state, implementation and claim for the current stage, and share 1.0.
   Match `gate/passed.json` to the stage, revision, seal commit, digest and row count. Inspect the observations and require a matching Verifier PASS.
   Only then does the Lead run `git tag "accepted-$N" "$SHA"`.

### Which work to repeat

Keep every attempt. The Verifier reports a product defect with its clause, expected and observed behaviour and a reproduction that keeps private inputs hidden.
The Lead assigns the repair and the owner commits a new revision. A service timeout counts as a defect.
Repeat the entire review with fresh private inputs. Stop for an unresolved blocker, three product blocks in one stage or exhausted time.

For a quality failure, commit the qualified incumbent, then the reference if needed, skipping duplicates.
The incumbent needs complete valid pairs and positive mean signed selection savings.
Private review requires positive mean signed savings or exact parity for a declared reference fallback.

For a demonstrably wrong assertion, record the conflicting clause and preserve the old history.
Correct just that check on pre-product history, confirm a new seal, reapply identical product trees and repeat verification.
For an environment failure, keep the revision and seal, fix the environment and use a fresh attempt directory.

## Stage 2 stayed open through two browser failures

All times below are UTC on December 19, 2026. All three attempts reviewed `642319ac` against seal `c466217`.

| UTC | Decision and evidence |
| --- | --- |
| [22:51:23](room.json#L18017) | Lead starts the five-part review handoff. The Verifier [confirms all five parts](room.json#L18336). |
| [22:52:21](room.json#L18492) | In `s2-2251`, the host Playwright cache lacks the full Chromium executable. |
| [22:52:46](room.json#L18698) | Lead holds acceptance, records zero product blocks and grants a fresh attempt after the running gate finishes. |
| [22:54:35](room.json#L18999) | With full Chromium installed, `s2-2251b` reaches Crashpad, which cannot write to its default location. |
| [22:54:51](room.json#L19072) | Lead compares the host reports. Both shares are 0.95833 rounded, below 1.0. |
| [22:55:02](room.json#L19085) | Lead requests a blank browser launch. Verifier [sets writable XDG configuration and cache paths and launches and closes Chromium](room.json#L19195) before the third host run. |
| [22:56:45](room.json#L19217) | Host exits zero on `s2-2251c`. Both earlier gates had succeeded. Verifier repeats the gate on fresh inputs. |
| [22:58:42](room.json#L19447) | PASS covers 110 of 110 private observations, 24 browser captures and share 1.0 in each organizer mode. |
| [22:58:56](room.json#L19555) | Lead tags the unchanged revision and [charges the overrun to Stage 3 exploration](room.json#L19614). |

The recovery required no human intervention. A useful setup check is to launch the full browser under the seat’s actual filesystem permissions even when the headless shell already works.

## Accepted work and verification limits

The clock starts at dispatch. The tag links show acceptance times, while the counts link to independent verdicts.
Both organizer modes returned share 1.0 on each accepted revision.

| Tag | Revision | Default | Elapsed | Private observations | Additional behaviour exercised |
| --- | --- | --- | ---: | ---: | --- |
| [accepted-1](room.json#L9807) | `dfb106d0` | Smooth | 14m 57s | [74/74](room.json#L9651) | Concurrent retries, process kill and import |
| [accepted-2](room.json#L19614) | `642319ac` | Calendar | 42m 59s | [110/110](room.json#L19447) | Stage 1 migration, exact replies and offline dashboard |
| [accepted-3](room.json#L29915) | `8e0b4a9c` | Balanced | 71m 47s | [130/130](room.json#L29783) | Both prior migrations, dependency cycles and restored history |
| [accepted-4](room.json#L45552) | `a02a7347` | Bundles | 151m 35s | [188/188](room.json#L45372) | Late corrections, three migrations and 180,000 simultaneous exposures |

The suites are cumulative, so the counts repeat obligations. The [seals](seals/) identify the suite bytes committed to before product work.
A digest alone cannot reconstruct the executable, recover the private inputs, establish that an assertion was right or reproduce a reported pass.
The organizer’s hidden results remain unknown.

### How much confidence to place in Bundles

The [selection results](room.json#L42715) put Bundles at 67.80 points, Horizon at 67.675 and adapted Balanced at 67.15.
That leaves just 0.125 points between the two challengers. In [confirmation](room.json#L45696), Bundles beat Balanced 62.10 to 61.45.
Its worst paired changes against Balanced were −1.2 points in selection and −0.2 in confirmation.

The [independent HTTP comparison](room.json#L45372) averaged 67.35 points across four quarters.
There was only one quarter per profile. Interrupted was weakest at 52.5 points.
These samples give little precision about the advantage on another fleet.

The Lead [asked for both sides of a constructed example](room.json#L38499).
The Analyst [measured 210 units of risk removed by Bundles against 180 by Balanced](room.json#L39176) in the first case.
When most deployments needed the same companion upgrade, Bundles removed 170 and Balanced still removed 180.
The Builder retained both cases in integration.

Exact dependency search can grow combinatorially. In the [integrated service](room.json#L44309), a cyclic plan with 9,000 upgrades took 800.5 ms,
leaving 199.5 ms of the one-second allowance. This measurement gives no worst-case guarantee.

## Time and model use

The [only human text](room.json#L96) arrived at 22:15:57 UTC on December 19, 2026.
The Lead [created the last tag](room.json#L45552) at 00:47:32 UTC on December 20 and [reported](room.json#L45696) at 00:48:29 UTC.
Dispatch through report took about 152m 33s, or 2.54 VM-hours, including waits.
The [full room](room.json) shows no further human steering, approvals or debugging help.

The 180-minute dispatch set cumulative acceptance targets of 18, 40, 75 and 160 minutes, reserving 20 minutes for delays, repairs and reporting.
Stage 2 finished 179 seconds late. Stage 3 finished 193 seconds early against its cumulative target.
The Lead could shorten exploration while keeping independent review intact.

Three choices had measurable costs.

- **Fresh comparisons.** Separating discovery from formal scoring limited the influence of a lucky trial.
  The [22 Stage 4 trials](room.json#L43047) took 343.305 seconds for selection and 153.924 seconds for confirmation.
- **Exclusive check windows.** The Lead serialized checks to reduce competition for the VM. Other seats had to wait to test while the Builder used
  [221 seconds for integration](room.json#L44309) and the Verifier used [548 seconds for Stage 4 review](room.json#L45372).
- **Repeated handoffs.** Restating inherited requirements made omissions visible in receipts.
  Stage 4 required seven parts for [integration](room.json#L43272) and another seven for [review](room.json#L44473).
  The export cannot isolate the token cost of those messages.

[Usage](usage.json) aggregates all four Codex sessions on `gpt-6.3-astra`.

| Token category | Run total |
| --- | ---: |
| Uncached input | 3,415,592 |
| Cache reads | 294,429,703 |
| Cache writes | 0 |
| Output | 402,556 |

Cache reads accounted for most tokens. The export supplies neither a seat-level split nor a per-run dollar breakdown.

## Set up a fresh run

The recorded host was an x86-64 AWS c6a.xlarge running Ubuntu 22.04 with four vCPUs and 8 GiB RAM.
Limit each service container to two CPUs and 3 GiB. Prepare Git, Docker, Band CLI, Codex and the official kit with its Python 3.12 virtual environment.
Install full Chromium and its headless shell. Test a blank launch with writable `XDG_CONFIG_HOME` and `XDG_CACHE_HOME` inside the seat environment.

Start in a fresh workspace containing the kit at `starfield-buildathon-2026`.
Set `SOURCE` to the absolute path of this submission clone. Use an empty result path and a configured setup Git identity.
Import only the original four mandates and gate from the setup commit.

```sh
KIT="$PWD/starfield-buildathon-2026"
PYTHON="$KIT/.venv/bin/python"
RESULT="$PWD/band-work/result-28"
EVIDENCE="$PWD/band-work/checks/r28"
PRIVATE="$PWD/band-work/r28-verifier-private"
mkdir -p "$EVIDENCE" "$PRIVATE"
git init -b main "$RESULT"
git -C "$SOURCE" archive 39c9c3cbe2ceca8f80cf033f26514674893075d0 mandates factory-bin | tar -x -C "$RESULT"
git -C "$RESULT" add mandates factory-bin
git -C "$RESULT" commit -m 'Initialize mandates and verification gate'
```

Restrict `PRIVATE` to the Verifier. Keep evidence, workloads and research tools outside the result.
Give each seat a fresh session, its own Git identity and the full mandate linked above.
Run 28 used the Band CLI and daemon with Codex app-server over stdio.
Use `workspace-write` with approval set to `never`. Disable web search, memories and subagents. Exclude prior runs and unrelated instructions.

### Additional Builder instructions

Make both [frontend app builder](mandates/builder-skills/frontend-app-builder.md) and
[frontend testing and debugging](mandates/builder-skills/frontend-testing-debugging.md) available to the Builder outside the initial result tree.
At [22:31:44 UTC on December 19](room.json#L11010), during Stage 2, the Builder read both from OpenAI’s `build-web-apps` plugin version 0.1.2.
Packaging commit `4a5132b` added the two files after the run. The submission records them as unmodified, with SHA-256 digests matching the originals on the run machine.
The [captured output](room.json#L11021) is truncated. The four original seat files remain unchanged.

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

Apply the acceptance checks above. For the published stages alone, the [README](README.md) gives the organizer commands that work without a private archive.

## Reuse on a different project

Keep the mandates, separate authorship and review, explicit receipts, precommitted checks and revision-specific verdicts.
Write a new dispatch defining the product, decision interface, baseline, representative inputs, promotion rule, resource limits and deadlines.
Replace Exposure’s quarters and loss calculation with measurements meaningful to that project. Build a new private ledger from its requirements.
The gate assumes stages 1 through 4, `stage-N` directories, `accepted-N` tags and the organizer’s isolated report fields.
Change those assumptions and the host command together if the new project uses a different release or test format.
