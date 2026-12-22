# Exposure · Run 39 · MillieMoon

> Local review copy. Codex compiled this evidence index for Frank Zhu. The event requires the participant to write both final documents. Keep this copy private.

The four Band seats built a service that helps operators decide which software upgrades fit a maintenance window. A scan can arrive after the planner has acted. The final version keeps the observation date and arrival order separate so a late report can change the historical picture without changing what the operator knew when making the decision.

The [single dispatch](room.json#L98) started the run at 09:52:00 UTC on 22 December 2026. The Lead reported tagging the fourth release at 12:19:47 UTC, 147 minutes and 47 seconds later. The [final report](room.json#L44518) arrived at 12:20:41 UTC.

| Stage | Service and launch instructions | Accepted commit | Independent checks | Verifier message |
| --- | --- | --- | ---: | --- |
| 1 | [Inventory, exposure and daily patch plans](stage-1/RUN.md) | `56869ee3` | 66/66 | [Review 100604](room.json#L9843) |
| 2 | [Ecosystems, policy windows and operations dashboard](stage-2/RUN.md) | `75748fc2` | 157/157 | [Review 102705](room.json#L17613) |
| 3 | [Dependency upgrades and historical inventory](stage-3/RUN.md) | `339a478a` | 203/203 | [Review 105512](room.json#L28830) |
| 4 | [Late scans, revised advisories and accepted risk](stage-4/RUN.md) | `927a75ba` | 319/319 | [Review 121114](room.json#L44196) |

Each stage is a standalone service. For a local preview, build from the last stage and bind the test endpoints to loopback.

```sh
cd stage-4
docker build -t exposure-r39 .
docker run --rm --cpus=2 --memory=3g -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-r39
```

Check `GET /health` and initialize the service with the organizer simulator. Open the [dashboard](http://127.0.0.1:8080/dashboard) with the operations token returned at reset. The [stage instructions](stage-4/RUN.md) describe how to keep state for recovery tests.

The [factory evidence](FACTORY.md) connects the [Band room](https://app.band.ai/rooms/28d1f937-705e-4e08-96ba-9f4ce2e257cd), [original export](room.json), [mandates](mandates/), [dispatch](DISPATCH.txt), [seals](seals/) and [model usage](usage.json). The local paired benchmark scored **66.735** across 24 simulated quarters. The organizer's hidden score is unknown.
