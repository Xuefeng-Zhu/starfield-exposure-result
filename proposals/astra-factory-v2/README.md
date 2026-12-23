# Proposal: factory v2 (Astra analysis of past BAND Dark Factory winners)

Draft for discussion, not used in any run yet. Codex gpt-6.2-astra read the winning factories from WeAreDevelopers x BAND (Oct 2026), the Nov 2026 SF Dossier buildathon, and the TLV Dispatch week, then proposed generic mandates for the Exposure track.

- `ANALYSIS.md`: what each winner did and what transfers to Exposure (links to `../winners/...` point to local clones of the public repos and are not included here)
- `RATIONALE.md`: each design choice, its source, the rubric line it serves, and its time cost
- `mandates/`: lead, builder, analyst (OpenCode), verifier (cross-family). `Model:`/`Provider:` are placeholders
- `DISPATCH.md`: the per-stage human message template
- `factory-bin/gate.py`: acceptance gate (seal, exact SHA, ledger coverage, frozen stages, isolated claim)
- `FACTORY-OUTLINE.md`: the measured FACTORY.md skeleton
- `vocab_check.py`: scans mandates for track vocabulary (0 hits at time of writing)

To adopt, copy `mandates/` into the repo root `mandates/` for a fresh run on a new branch.
