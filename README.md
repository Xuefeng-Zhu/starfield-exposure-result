# Exposure · Run 39

**Four Band agents took a patch planner through four accepted stages in 147 minutes and 47 seconds.** Frank Zhu sent [one dispatch](room.json#L98) at 09:52:00 UTC on December 22, 2026. The Lead [tagged the final revision](room.json#L44328) at 12:19:47 UTC. All four seats ran [Codex with `gpt-6.3-astra`](usage.json).

Frank Zhu (@frankzhu94) · MillieMoon · Starfield Dark Factory Hackathon · Exposure track · [Band room](https://app.band.ai/rooms/28d1f937-705e-4e08-96ba-9f4ce2e257cd) · [Full session export](room.json)

**[Watch the demo (4:40)](https://www.youtube.com/watch?v=UeqlIimj7j0) · [View the presentation (PDF)](docs/Exposure-R39-Evidence.pdf)**

### Stage 4 dashboard · Desktop (1280 px) and mobile (375 px)

<p>
  <a href="docs/dashboard/fleet-1280.png"><img src="docs/dashboard/fleet-1280.png" width="78%" alt="Desktop at 1280 px. Day 23 shows 244 open exposures, 5 overdue and 1 exploited."></a>
  <a href="docs/dashboard/fleet-375.png"><img src="docs/dashboard/fleet-375.png" width="20%" alt="Mobile at 375 px. Day 23 shows 244 open exposures, 5 overdue and 1 exploited."></a>
</p>

These screenshots show the running service with the public simulator’s interrupted profile (seed 121, 42 deployments, 4 teams, 380 advisories). Day 23 follows 24 simulation steps. Select an image to view it at full size.

<details>
<summary>Invalid token, ecosystem filter and empty state at both widths</summary>

**Invalid token** · The dashboard asks for a valid operations token and hides fleet data.

<p>
  <a href="docs/dashboard/invalid-token-1280.png"><img src="docs/dashboard/invalid-token-1280.png" width="78%" alt="Desktop at 1280 px. The operations token was rejected. Open fleet is available to retry."></a>
  <a href="docs/dashboard/invalid-token-375.png"><img src="docs/dashboard/invalid-token-375.png" width="20%" alt="Mobile at 375 px. The operations token was rejected. Open fleet is available to retry."></a>
</p>

**Ecosystem filter** · Selecting <code>crane</code> narrows the list while the totals still cover the fleet.

<p>
  <a href="docs/dashboard/filtered-1280.png"><img src="docs/dashboard/filtered-1280.png" width="78%" alt="Desktop at 1280 px. The list shows only crane packages. Fleet totals still show 244 open exposures."></a>
  <a href="docs/dashboard/filtered-375.png"><img src="docs/dashboard/filtered-375.png" width="20%" alt="Mobile at 375 px. The list shows only crane packages. Fleet totals still show 244 open exposures."></a>
</p>

**Empty state** · Immediately after reset, the dashboard shows zero open exposures.

<p>
  <a href="docs/dashboard/empty-1280.png"><img src="docs/dashboard/empty-1280.png" width="78%" alt="Desktop at 1280 px. Day 0 after reset. No open exposures."></a>
  <a href="docs/dashboard/empty-375.png"><img src="docs/dashboard/empty-375.png" width="20%" alt="Mobile at 375 px. Day 0 after reset. No open exposures."></a>
</p>

</details>

## Should the operator retry a patch?

A maintenance window opens. Yesterday’s upgrade has no confirming scan. Retrying might waste the last available slot. Skipping it might leave several deployments exposed because they depend on the same library.

Exposure tracks installed versions, calculates risk and proposes upgrades within the available slots. The final planner, **Caution**, considers whether one deployment has gone quiet or several on the same team have stopped reporting. A plan never changes the recorded inventory. Only a scan can do that.

### A late scan changed the experiment

The Analyst initially grouped deployments by the date on a scan. The [Lead spotted a problem](room.json#L37958). A report dated Tuesday could arrive on Thursday. Counting it on Tuesday would give Wednesday’s planner information it could not yet have.

The [Builder explained the recorded order](room.json#L38100). The [Analyst reran the comparison](room.json#L38574) using only reports that had arrived before each decision. In one interrupted simulation, switching policy for one day (day 36) gave up a shared library retry for plain fixes and cost **513,963 additional loss units** by the end of the quarter. This was a discovery experiment. The team then tested competing retry rules on fresh quarters.

## Where to check the result

| Judging area | Evidence from Run 39 |
| --- | --- |
| Factory | The Verifier [committed the Stage 4 test digest](room.json#L33601) before either author committed product changes. The Lead [confirmed the digest](room.json#L33821). The [gate](factory-bin/gate.py) checked it against the candidate history. |
| Exposure score | In the [independent Stage 4 review](room.json#L44196), Caution averaged **73.725 points** across four 90-day simulations. The lowest score was 71.7 on the standard profile. The organizers’ hidden score is unknown. |
| Agent teamwork | The [Analyst handed off the policy hash](room.json#L40841). After forced stops on day 44, the [Builder reproduced 360 daily plans](room.json#L42844), 33,688 upgrades and the original loss in each of four simulations. |
| App | The [Stage 2 review](room.json#L17613) recorded 28 masked Chromium screenshots across two widths. The [final review](room.json#L44196) repeated the browser checks alongside migration and recovery tests. |

## Accepted stages

Each folder builds independently. The Verifier checked the tagged commit in both host and isolated modes. Each mode returned a share of 1.0 on the organizer’s published checks. The private counts are cumulative and repeat earlier requirements.

| Runbook | Added in this stage | Default planner | Revision | Private observations |
| --- | --- | --- | --- | ---: |
| [Stage 1](stage-1/RUN.md) | Inventory scans, exposure tracking and patch plans | `frozen_sparse` | `56869ee3` | [66/66](room.json#L9843) |
| [Stage 2](stage-2/RUN.md) | Ecosystems, release calendars and dashboard | `target` | `75748fc2` | [157/157](room.json#L17613) |
| [Stage 3](stage-3/RUN.md) | Dependency paths and end-of-day history | `anticipate` | `339a478a` | [203/203](room.json#L28830) |
| [Stage 4](stage-4/RUN.md) | Late scans, advisory revisions and accepted risk | `caution` | `927a75ba` | [319/319](room.json#L44196) |

[FACTORY.md](FACTORY.md) explains the [dispatch](DISPATCH.txt), role boundaries, selection rules, failure handling and costs. The four [seat mandates](mandates/) are unchanged. The Builder also read [two frontend skills](mandates/builder-skills/) during Stage 2. The repository includes copies for disclosure.

## Run the Stage 4 service

Start Docker, then run these commands from the submission root.

```sh
cd stage-4
docker build -t exposure-r39 .
docker run --cpus=2 --memory=3g -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-r39
```

Wait for HTTP 200 from `GET /health`. Use the [Exposure simulator](https://github.com/band-ai/starfield-buildathon-2026/tree/eaa253c6a54a2c5bb65bc094519f5508f76f1979/challenges/exposure) to initialize a fleet through `POST /_test/reset`. Open the [dashboard](http://127.0.0.1:8080/dashboard) and enter the `ops_token` that the caller supplied in the reset request. The reset returns HTTP 204 with no body. Filter exposures by ecosystem, then refresh. Keep test endpoints, tokens and exported snapshots private.

To inspect a late correction, consider a day 6 scan that arrives on day 10. After the service accepts it, make two authorized reads on a fleet with that history.

| Request | Question |
| --- | --- |
| `GET /summary?as_of=7` | What does the corrected record now show for day 7? |
| `GET /summary?as_of=7&known=9` | What could the operator have known about day 7 by the end of day 9? |

## Run the organizer checks

Prepare the [organizer kit](https://github.com/band-ai/starfield-buildathon-2026/blob/eaa253c6a54a2c5bb65bc094519f5508f76f1979/docs/participant-guide.md) and activate its Python environment. From the kit root, set `RESULT` to the absolute path of a fresh clone of this repository.

```sh
python -m harness check "$RESULT" --track exposure
python -m harness run --track exposure --repo "$RESULT" --all --mode isolated
```

The [seals](seals/) contain only digests. The published checks can run from this clone. Reproducing the private tests would also require the Verifier’s separate suites and inputs.
