# Exposure · run 3

Team **frankzhu94 (Xuefeng Zhu)** entered the `exposure` track of the Starfield Dark Factory Hackathon. Three Band Desktop seats built a service that tracks deployed software, identifies exposure to advisories and plans upgrades within a daily maintenance budget.

## Read the repository

Start with [FACTORY.md](FACTORY.md) for setup, review decisions, accepted commits, timing and cost. [mandates/](mandates/) holds the standing instructions for each seat. The submission uses `room.json` for the full Band session and `usage.json` for model usage. Match the room’s `CANDIDATE` and `VERDICT` messages to Git history by commit ID.

Each folder contains a standalone service, Dockerfile and run instructions. The coordinator copied each accepted stage forward before the implementer extended it.

| Run instructions | Added in this stage | Host | Isolated |
|---|---|---:|---:|
| [Stage 1](stage-1/RUN.md) | Fleet, feed, scans, exposure deadlines and patch plans | 8/8 | 8/8 |
| [Stage 2](stage-2/RUN.md) | Four ecosystems, shared slots and operations dashboard | 20/20 | 20/20 |
| [Stage 3](stage-3/RUN.md) | Dependency constraints, exposure paths and historical reads | 26/26 | 26/26 |
| [Stage 4](stage-4/RUN.md) | Advisory corrections, late scans, accepted risk and failed upgrades | 32/32 | 32/32 |

Both fresh-clone runs claimed stages **1 through 4**, with **86/86** required shipped checks per mode. Counts include earlier suites for each folder. Held checks and official scoring remain with the organizers.

## Run locally

For the complete service, start in `stage-4/` and follow [RUN.md](stage-4/RUN.md) on a Linux Docker host. Each stage’s build context is its own directory. All four runbooks use matching directories and image tags.

Docker may omit the published port on an internal network. If localhost is unreachable, use the container’s bridge address from the host. For stage 4, after starting the container, run

```sh
addr=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' exposure-r3-4)
curl --noproxy '*' --fail "http://$addr:8189/health"
printf 'http://%s:8189/dashboard\n' "$addr"
```

Initialize a test fleet with `POST /_test/reset`, open the printed URL and enter the fleet’s ops token. Keep the network private. The unauthenticated test export includes credentials.
