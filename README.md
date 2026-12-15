# Toy rehearsal result (practice track)

Team: frankzhu94 (Xuefeng Zhu). Track: `toy` (unscored practice for the Starfield x BAND Dark Factory hackathon).

This repository is the output of a three-seat band running in Band Desktop (OpenCode harness, model `opencode/muse-ember-1.1-free`):

- `mandates/` holds one file per seat (coordinator, implementer, reviewer). Each starts with its harness and model.
- `stage-1/` to `stage-4/` are the four phases. Each is a complete standalone service with its own Dockerfile, RUN.md and source, built by copying the previous accepted phase forward and extending the copy.
- `FACTORY.md` describes the factory: seats, setup, design choices, measured time and spend, and how bad work is caught.
- `room.json` is the full room session downloaded from Band (added after the run).

Reading order: FACTORY.md, then mandates/, then the git log (one operator commit for the scaffold and mandates, then one seat commit per phase), then room.json.
