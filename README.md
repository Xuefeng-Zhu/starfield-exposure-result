# Exposure · Run 28

Frank Zhu (@frankzhu94) · Starfield Dark Factory · Exposure track

A patch plan is a proposal. Only a scan can tell an operator what actually changed. This service keeps that distinction even when a scan arrives two weeks late. Operators can compare corrected history with what they knew when they made a decision.

Four Band seats built the service in [one room](https://app.band.ai/rooms/11950270-5336-4b51-819b-28bb77324324). The [full session](room.json) is the portable record. The team received a single [dispatch](DISPATCH.txt) and opened the four specifications in order.

## Run the service

Each folder builds independently. Choose one and follow its runbook. For the final service, start Docker and run the following from the repository root.

```sh
cd stage-4
docker build -t exposure .
docker run --cpus=2 --memory=3g -e PORT=8080 -p 127.0.0.1:8080:8080 exposure
```

Wait for HTTP 200 at `/health`. Initialize a fleet using the [official Exposure simulator](https://github.com/band-ai/starfield-buildathon-2026/tree/main/challenges/exposure). Open [the dashboard](http://localhost:8080/dashboard) with the ops token from the reset. Filter open exposures by ecosystem and inspect the acceptance dates. Compare two authorized API reads, `/summary?as_of=7` and `/summary?as_of=7&known=9`, after a later correction. The second leaves out evidence that arrived after day nine. Keep test endpoints and exported snapshots private.

## Inspect the work

| Runbook | What changed | Planner | Accepted revision |
| --- | --- | --- | --- |
| [Stage 1](stage-1/RUN.md) | Scans, exposure tracking and upgrade planning | Smooth | dfb106d0 |
| [Stage 2](stage-2/RUN.md) | Ecosystems, release calendars and the dashboard | Calendar | 642319ac |
| [Stage 3](stage-3/RUN.md) | Dependency paths and end-of-day history | Balanced | 8e0b4a9c |
| [Stage 4](stage-4/RUN.md) | Late evidence, revisions and accepted risk | Bundles | a02a7347 |

Read [FACTORY.md](FACTORY.md) for the handoff procedure, the failed Stage 2 checks and the cost of review. The [mandates](mandates/) describe the four roles. The [gate](factory-bin/gate.py) checks evidence against the [committed digests](seals/). Private workloads were kept outside the repository. [usage.json](usage.json) covers the four Codex sessions.

To repeat the shipped checks, follow the [participant guide](https://github.com/band-ai/starfield-buildathon-2026/blob/main/docs/participant-guide.md) to set up the organizer kit and activate its environment. From the kit root, point RESULT at a fresh clone.

```sh
python -m harness check "$RESULT" --track exposure
python -m harness run --track exposure --repo "$RESULT" --all --mode isolated
```

All four accepted revisions claimed their stages on the shipped checks. Only the organizers can determine the hidden results.
