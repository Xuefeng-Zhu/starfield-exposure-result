# Exposure · Run 28

**One human dispatch, four Band seats, four accepted stages in 151m 35s.**
The [dispatch](room.json#L96) arrived at 22:15:57 UTC on December 19, 2026. The Lead [tagged the final revision](room.json#L45552) at 00:47:32 UTC on December 20.
FZ94 Lead R28, FZ94 Builder R28, FZ94 Analyst R28 and FZ94 Verifier R28 all ran [`gpt-6.3-astra`](usage.json).

The service tracks software exposures and plans upgrades, letting operators compare corrected scan history with what they knew when they made a decision.

Frank Zhu (@frankzhu94) · Starfield Dark Factory Hackathon · Exposure track · [Band room](https://app.band.ai/rooms/11950270-5336-4b51-819b-28bb77324324) · [Full room export](room.json)

## Run evidence

| Judging area | What happened in Run 28 |
| --- | --- |
| Factory | Before either author committed Stage 4 code, the Verifier [published a digest](room.json#L33098) of the private suite. The [gate](factory-bin/gate.py) checked the suite against that [digest](seals/stage-4.sha256) and verified the commit history. |
| Exposure score | In the [Verifier’s Stage 4 comparison](room.json#L45372), Bundles averaged **67.35 points** over four quarters, one per profile. Interrupted was lowest at 52.5. The organizers’ hidden results are unknown. |
| Agent Teamwork | The [Analyst supplied the planner hash and expected loss](room.json#L43047). The [Builder reproduced the plans and losses](room.json#L44309) in the merged service. The [Lead checked the delivered hash](room.json#L45552) before tagging. |
| App | The [Stage 2 dashboard review](room.json#L19447) covered 24 Chromium captures at 375 and 1280 px. The Verifier reported no overflow, failed interactions or external requests. |

### Why Stage 2 took three attempts

The sealed private checks [passed on both early attempts](room.json#L19217), but the host-mode browser check could not start.
First, Playwright [lacked full Chromium](room.json#L18492). Once installed, [Crashpad could not write to its default location](room.json#L18999).
With writable XDG configuration and cache directories, the [third attempt passed](room.json#L19447) and the Lead [tagged the unchanged revision](room.json#L19555) `642319ac`.

## Accepted stages

Each runbook covers a standalone build. The linked verdicts record the cumulative private observations and the shipped checks in host and isolated modes.

| Runbook | Added in this stage | Default planner | Tagged revision | Private observations passed |
| --- | --- | --- | --- | ---: |
| [Stage 1](stage-1/RUN.md) | Scans, exposure tracking and upgrade plans | Smooth | `dfb106d0` | [74/74](room.json#L9651) |
| [Stage 2](stage-2/RUN.md) | Ecosystems, release calendars and dashboard | Calendar | `642319ac` | [110/110](room.json#L19447) |
| [Stage 3](stage-3/RUN.md) | Dependency paths and end-of-day history | Balanced | `8e0b4a9c` | [130/130](room.json#L29783) |
| [Stage 4](stage-4/RUN.md) | Late scans, advisory revisions and risk acceptance | Bundles | `a02a7347` | [188/188](room.json#L45372) |

[FACTORY.md](FACTORY.md) explains the [dispatch](DISPATCH.txt), handoffs, acceptance rules and time spent on review.
The four original [mandates](mandates/) are unchanged. The Builder used [two additional skills](mandates/builder-skills/) during Stage 2. Their files were added to the repository after the run.

## Start Stage 4

With Docker running, start from the submission root.

```sh
cd stage-4
docker build -t exposure .
docker run --cpus=2 --memory=3g -e PORT=8080 -p 127.0.0.1:8080:8080 exposure
```

Wait for HTTP 200 from `GET /health`. Initialize a fleet through `POST /_test/reset` using the [Exposure simulator](https://github.com/band-ai/starfield-buildathon-2026/tree/main/challenges/exposure).
Open the [dashboard](http://localhost:8080/dashboard) and enter the ops token from the reset. Keep test endpoints and snapshots private.

For a day 6 scan received on day 10, compare two authorized reads. `GET /summary?as_of=7` includes the correction.
`GET /summary?as_of=7&known=9` shows day 7 using only evidence available by day 9.

## Run the organizer checks

Follow the [participant guide](https://github.com/band-ai/starfield-buildathon-2026/blob/main/docs/participant-guide.md) to prepare the kit and activate its environment.
From the kit root, set `RESULT` to the absolute path of a fresh submission clone and run the following commands.

```sh
python -m harness check "$RESULT" --track exposure
python -m harness run --track exposure --repo "$RESULT" --all --mode isolated
```

These commands run the shipped checks. The [seals](seals/) contain digests only, so the private suites cannot be replayed from this repository.
