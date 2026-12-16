# Stage 4 — run instructions

Working directory for all commands below: this folder (`stage-4/`).

## Docker (used by the harness)

```sh
docker build -t exposure-stage4 .
docker run --rm -e PORT=8080 -p 8080:8080 exposure-stage4
```

The service listens on `0.0.0.0:$PORT` (default 8080) and answers
`GET /health` with 200 once ready. State is kept in `/app/data/state.jsonl`
inside the container filesystem, fsynced before every mutating response,
so it survives an abrupt container restart. No outbound network is needed
at run time (standard library only). The operations dashboard is served at
`GET /dashboard` by the service itself.

## Local without Docker

```sh
PORT=8080 EXPOSURE_STATE_FILE=./data/state.jsonl python3 app.py
```

## Smoke check

```sh
curl -s http://localhost:8080/health
curl -s -X POST http://localhost:8080/_test/reset -H 'Content-Type: application/json' \
  -d '{"teams":[{"team_id":"t1","token":"team-tok"}],"deployments":[{"deployment_id":"d1","team_id":"t1","criticality":3,"windows":[0,3]}],"feed_token":"feed-tok","scanner_token":"scan-tok","ops_token":"ops-tok"}'
curl -s http://localhost:8080/dashboard | head -5
```
