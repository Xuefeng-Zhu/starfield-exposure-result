# Dark Factory entry: exposure track

Team: frankzhu94 (Xuefeng Zhu). Track: `exposure`. Starfield x BAND Dark Factory hackathon.

A band of three coding-agent seats ran in Band Desktop (OpenCode harness, model `opencode/muse-ember-1.1-free`) and built four stages of the exposure service from the organizer's specs. The code under `stage-1/` to `stage-4/` was written by the implementer seat in the room; the operator wrote only the mandates, this README and FACTORY.md, and the usage file.

## How to read this repository

| Path | What it is |
|---|---|
| `FACTORY.md` | The factory: seats, how to stand it up, design choices, measured time and token use, failure handling, and what went wrong |
| `mandates/` | One file per seat (coordinator, implementer, reviewer), each starting with Harness, Model and Provider |
| `room.json` | The full room session downloaded from Band (room `exposure-run`) |
| `usage.json` | Output of `python -m harness usage`. It is empty because the seats ran on OpenCode, which that command does not read; real figures are in FACTORY.md |
| `stage-1/` ... `stage-4/` | One complete standalone service per stage (Dockerfile, RUN.md, source), each a copy of the previous stage extended |

Each stage folder builds from its own Dockerfile by following its RUN.md. Git history: one operator commit for the mandates, then the implementer seat's commits in the order of the room's CANDIDATE messages.

Shipped-check result on this repository: stages 1 to 4 each claim their own stage, in host mode and in isolated mode (see FACTORY.md for the lines).
