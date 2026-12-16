# Exposure · run 5

Team **frankzhu94 (Xuefeng Zhu)** entered the `exposure` track of the Starfield Dark Factory Hackathon. Three Band Desktop seats built a service that tracks deployed packages, identifies exposure to advisories and plans upgrades within a daily maintenance budget.

## Read the repository

[FACTORY.md](FACTORY.md) describes the team, review decisions, accepted commits, time and model spend. [mandates/](mandates/) contains the three seats’ standing instructions. The harness recorded all three Codex sessions in [usage.json](usage.json). The full Band room export (`room.json`) is pending GUI download.

Each stage contains a standalone Python standard library service, a Dockerfile and a runbook. The coordinator copied each accepted folder forward before the implementer extended it.

| Run instructions | Added in this stage | Host | Isolated |
|---|---|---:|---:|
| [Stage 1](stage-1/RUN.md) | Fleet, advisory feed, scans, exposure deadlines and patch plans | 8/8 | 8/8 |
| [Stage 2](stage-2/RUN.md) | Ecosystem version rules, shared slots, yanks, freezes and a dashboard | 20/20 | 20/20 |
| [Stage 3](stage-3/RUN.md) | Dependency constraints, exposure paths and historical reads | 26/26 | 26/26 |
| [Stage 4](stage-4/RUN.md) | Advisory amendments and withdrawals, late scans and risk acceptances | 32/32 | 32/32 |

The operator’s fresh-clone runs at `b914460` claimed stages 1 through 4 and passed **86/86 shipped checks in each mode**. Each row includes earlier suites run against that folder. Held checks and official scoring remain with the organizers.

## Run locally

Choose a stage above and follow its runbook from that folder. For the complete service, start at the repository root and run the [stage 4 commands](stage-4/RUN.md).

```sh
cd stage-4
docker build -t exposure-r5-s4 .
docker run -d --name exposure-r5-s4 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18621:8080 exposure-r5-s4
```

Wait for `curl -fsS http://127.0.0.1:18621/health` to return `{"status":"ok"}`. Stages 2 through 4 serve a dashboard. Once the fleet has been initialized, open the [stage 4 dashboard](http://127.0.0.1:18621/dashboard) and enter its ops token to inspect risk and filter exposures.

To run directly with Python 3.12 from the stage folder, use a separate data directory for each stage.

```sh
PORT=18621 DATA_DIR=/tmp/exposure-r5-s4 python3 -B server.py
```

Run one instance per port. Docker keeps the journal in `/data` across restarts of the same container. Restrict test endpoints to trusted clients. Reset and import replace state, and exports contain sensitive history.
