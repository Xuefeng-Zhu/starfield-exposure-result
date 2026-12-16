# Set up once before the judged rooms

Create four distinct Band Desktop seats named lead, builder, analyst and verifier. Fill the mandate headers with the exact configured IDs, provider and actual effort if applicable. Give each its own Git identity, checkout, available ports and verified absolute paths. Provide the kit's Python 3.12+ environment, Docker, Chromium, a clean result repo, a verifier-only suite directory and durable evidence storage. Run the verifier under a separate OS account or equivalent file permissions. Give only that account and the operator access to its suite directory. Keep secrets outside every checkout and room. Rehearse the whole loop on toy including reciprocal mentions, isolated image startup and the gate's failure path. At stage 0 have lead commit the filled mandates and factory-bin/gate.py. Run this fixed copy of the gate throughout.

For each stage use a fresh room or continue the same judged room. Replace every bracketed item, send the following as one human message, then let the seats finish or report blocked. For N > 1, supply the prior accepted tag and cumulative specs. Give the verifier clean-build automation and a behavioural interface. Builders receive the seal digest only.

## Human message

@lead Build stage [N] of Exposure in [absolute result repo], extending [previous accepted tag or empty]. The authoritative requirements are [current spec full text or absolute path] and [accepted earlier specs]. Share the whole task, clauses and exact paths with all owners. The kickoff is [absolute kit]. Use [absolute Python] and [absolute evidence root]. This stage's elapsed budget is [35/40/40/45 minutes respectively, plus agreed share of 20-minute overall reserve]. No further human decisions. Return the candidate SHA, gate outcome, limitations and elapsed time.

Build only stage [N] in its own complete folder, starting from the accepted predecessor. Deliver Dockerfile and RUN.md. Meet all specified bounds, including no outbound runtime network, 2 vCPU and 3 GiB. Require a cold start within 60 s, concurrent checks up to 50 in flight and individual request deadlines, including the longer import/reset exceptions. Carry earlier clauses forward with explicit supersessions. Stage 2 onward, cover every named UI state and interaction in Chromium at 375 and 1280 px and retain screenshots.

Use the stage's specified starting policy as a switchable reference. Analyst owns that module and its experiments. Use only this stage's permitted world_N simulator and held.quarter_score interface as documented in the guide. Keep graded check sources closed. Compare paired loss on fresh local quarters, audit the simulated state, measure individual deadline misses and report invalid quarters. Include multiple profiles when supported. Try at most one tuned alternative per stage. Verify on separate fresh seeds, retain the compliant baseline when the alternative fails validity or held-out mean improvement. Never embed a seed, simulator lookahead or observed fixture in the product.

Follow the seal and gate protocol below. Record real @handle replies in both directions, an evidence-backed verdict on each candidate and author commits along the way. Report BLOCK when required evidence is missing.

## Seal and gate protocol supplied with the dispatch

1. Lead and verifier reconcile cumulative numbered obligations. Verifier builds a private, self-contained Python zipapp containing ledger.json (object mapping unique clause IDs to citations and obligations) and __main__.py. Include rows for clean startup, critical probe sensitivity, held-out comparison, applicable timing and browser states. Use fresh private seeds for replacement candidates. Keep executable inputs private until the run closes.
2. In the private work area run `python -m zipapp suite-src -o suite.pyz`. Commit just its 64-character SHA-256 plus newline to `seals/stage-N.sha256` in the result repo before anyone commits stage-N files. Verifier posts that full seal commit. Both authors branch from it and integrate their disjoint work without rebasing. Avoid even a copy-forward commit before the seal. Save the original zipapp for replay; publish safe suites after the judged run. A wrong sealed requirement is a documented BLOCK under this simple protocol.
3. The zipapp receives three positional arguments, the detached clone, N and a new evidence directory. It launches and tears down fresh services following RUN.md, writes logs, paired losses and browser captures outside the clone, and writes rows.json there. Each sealed ID maps to an object such as `{"pass": true, "observed": "37 attempted; 37 persisted; restart.log lines 8–12"}`. Measure the underlying behaviour and exit nonzero on failure. Include the reference outcome or improvement rule in the sealed assertions. For a BLOCK, retain partial evidence.
4. Lead and verifier use one observed invocation per candidate. Verifier operates the gate on behalf of lead; lead checks its exit receipt against the announced SHA, seal and verifier's addressed verdict. Run in the kit interpreter with fresh evidence destination:

```sh
"$PYTHON" "$STAGE0/factory-bin/gate.py" --repo "$RESULT" --kit "$KIT" \
  --stage "$N" --track exposure --revision "$SHA" --seal "$SEAL" \
  --suite "$PRIVATE/suite.pyz" --out "$EVIDENCE/$N/$SHA"
```

The gate runs `python -m harness run --track exposure --repo <fresh clone> --stage N --mode isolated`. For genuine infrastructure retries use a new evidence directory and preserve the failed attempt. The proposed factory requires all shipped checks to pass (share 1.0), stricter than the event’s stage-claim threshold. Only lead records `git tag accepted-N <full candidate SHA>` after both passes. Keep the evidence and room timestamp with the tag. The script enforces digest, ordering, cumulative file integrity, ledger coverage and the official claim. Seat identity, semantic adequacy, private workspace access and the tag decision depend on the configured environment and seat behaviour.

After the run the operator exports full room log(s), produces usage.json, writes README.md and FACTORY.md, and prepares the required deck and working-room video. Check a fresh clone with `python -m harness check <clone> --track exposure`, `python -m harness run --track exposure --repo <clone> --all --mode isolated`, and each RUN.md.
