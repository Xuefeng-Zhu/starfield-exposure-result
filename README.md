# Exposure · run 8

Team **frankzhu94 (Xuefeng Zhu)** entered the `exposure` track of the Starfield Dark Factory Hackathon. Three Band Desktop seats built a service that tracks deployed packages, identifies exposure to advisories and plans upgrades within a daily maintenance budget.

## Read the repository

[FACTORY.md](FACTORY.md) describes the team, review decisions, accepted commits, time and model spend. [mandates/](mandates/) contains the three seats’ standing instructions. The full Band room export (`room.json`) is pending. The harness omits OpenCode sessions from [usage.json](usage.json). FACTORY.md reports tokens and spend from OpenCode’s records.

Each stage contains a standalone Python standard library service, a Dockerfile and a runbook. The coordinator copied each accepted folder forward before the implementer extended it.

| Run instructions | Added in this stage | Host | Isolated |
|---|---|---:|---:|
| [Stage 1](stage-1/RUN.md) | Fleet, advisory feed, scans, exposure deadlines and patch plans | 8/8 | 8/8 |
| [Stage 2](stage-2/RUN.md) | Ecosystem version rules, shared slots, yanks, freezes and a dashboard | 20/20 | 20/20 |
| [Stage 3](stage-3/RUN.md) | Dependency constraints, exposure paths and historical reads | 26/26 | 26/26 |
| [Stage 4](stage-4/RUN.md) | Advisory amendments and withdrawals, late scans and risk acceptances | 32/32 | 32/32 |

Fresh-clone runs at `b490183` claimed stages 1 through 4 and passed **86/86 shipped checks in each mode**. Each row includes earlier suites run against that folder. A separate maximum-size replay found planner timeouts in stages 3 and 4. See [the limitations](FACTORY.md#objective-and-limitations). Held checks and official scoring remain with the organizers.

## Run locally

Choose a stage above and run its commands from that folder. For the complete service, start at the repository root and run the [stage 4 Docker commands](stage-4/RUN.md).

```sh
cd stage-4
docker build -t exposure-stage4 .
docker run --rm -p 8080:8080 -e PORT=8080 exposure-stage4
```

Alternatively, from the chosen stage folder, run the host command shared by all four runbooks.

```sh
PORT=8080 EXPOSURE_STATE_FILE=./data/state.jsonl python3 app.py
```

Run one service at a time on port 8080. Use a separate `EXPOSURE_STATE_FILE` per stage to keep test data separate. The service syncs an append-only event log to disk and replays it at startup. Removing the container discards its state unless you mount a volume at `/app/data`.

From another terminal, run `curl http://127.0.0.1:8080/health`. Stages 2 through 4 also serve the [dashboard](http://127.0.0.1:8080/dashboard).
