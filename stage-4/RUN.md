# Exposure Stage 4

From this directory, build and start the service with Docker.

```sh
docker build -t exposure-stage-4 .
docker run -d --name exposure-stage-4 --cpus 2 --memory 3g \
  -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-stage-4
curl -f http://127.0.0.1:8080/health
```

The service listens on `PORT` and stores its SQLite database in `/data`. Its container
needs no outbound access. Use `docker restart exposure-stage-4` to restart the same
container with its stored state. To keep the database when replacing the container, mount
a named volume at `/data`.

The image starts empty. Seed teams, deployments and bearer credentials with
`POST /_test/reset`. Send a unique `Idempotency-Key` for each new authenticated mutation.
Test exports contain the service's credentials and are intended for local state transfer.
To continue a Stage 1, 2 or 3 fleet, send its unchanged export JSON to Stage 4 `POST /_test/import`.
Earlier retry responses retain their exact bodies. A Stage 2 export establishes its own
`as_of` cutoff. A Stage 3 export keeps its existing `as_of` cutoff and sets the earliest
allowed scan and `known` day to its highest accepted day.

Open [the operations dashboard](http://127.0.0.1:8080/dashboard) and enter the ops token
from reset or import. The page, style and script come from this service.

Use `-e EXPOSURE_POLICY=reference` on `docker run` to select the Stage 4 starting policy.
Use `-e EXPOSURE_POLICY=alternative` to evaluate the alternative. Omitting the variable
uses the default declared in `policy.py`.

For development with Python 3.12, run `EXPOSURE_DATA=./data PORT=8080 python server.py`.
The service uses the standard library.

## Organizer checks

Set `RESULT_REPO` to an absolute path to a checkout at the revision under test.
From the kit root, use a fresh evidence directory for each run.

```sh
cd /workspace/starfield-buildathon-2026
RESULT_REPO=/workspace/band-work/result-10
EVIDENCE=$(mktemp -d /workspace/band-work/checks/r10/4/organizer.XXXXXX)
HOST_EVIDENCE="$EVIDENCE/host"
ISOLATED_EVIDENCE="$EVIDENCE/isolated"

.venv/bin/python -m harness run --track exposure --repo "$RESULT_REPO" --stage 4 --mode host --out "$HOST_EVIDENCE"
.venv/bin/python -m harness run --track exposure --repo "$RESULT_REPO" --stage 4 --mode isolated --out "$ISOLATED_EVIDENCE"
```
