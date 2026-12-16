# Exposure · run 10

Team **frankzhu94 (Xuefeng Zhu)** entered the `exposure` track of the Starfield Dark Factory Hackathon. This run repeated the four-seat "factory v2" design from run 9 (lead, builder, analyst, verifier) with three generic mandate fixes, and ran every seat on Codex `gpt-6.2-sol`.

**Result: all four stages accepted.** The lead posted its final report at 02:41:12 PST on 16 December 2026, 1 h 57 min after the first seat message.

## Read the repository

[FACTORY.md](FACTORY.md) describes the team, the mandate fixes, the seal correction in stage 4, accepted commits, time and tokens. [mandates/](mandates/) contains the four seats' standing instructions, and [seals/](seals/) holds each stage's sealed-suite digest. [usage.json](usage.json) records the four Codex seat sessions by hand. The full Band room export (`room.json`) is pending GUI download.

Each stage contains a standalone Python standard library service, a Dockerfile and a runbook. Stages 2 to 4 serve a dashboard.

| Run instructions | Added in this stage | Host | Isolated |
|---|---|---:|---:|
| [Stage 1](stage-1/RUN.md) | Fleet, advisory feed, scans, exposure deadlines and patch plans | 8/8 | 8/8 |
| [Stage 2](stage-2/RUN.md) | Ecosystem version rules, shared slots, yanks, freezes and a dashboard | 20/20 | 20/20 |
| [Stage 3](stage-3/RUN.md) | Dependency constraints, exposure paths and historical reads | 26/26 | 26/26 |
| [Stage 4](stage-4/RUN.md) | Advisory amendments and withdrawals, late scans and risk acceptances | 32/32 | 32/32 |

The operator's fresh-clone runs at `9cd99d0` claimed stages 1 through 4 and passed **86/86 shipped checks in each mode** (host `r10-final-01`, isolated `r10-final-02`). Each row includes earlier suites run against that folder. Held checks and official scoring remain with the organizers.

## Run locally

Choose a stage above and follow its runbook from that folder. For the complete service, start at the repository root and follow the [stage 4 commands](stage-4/RUN.md).
