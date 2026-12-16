# Exposure Stage 3

From this directory, build and start the service with Docker.

```sh
docker build -t exposure-stage-3 .
docker run -d --name exposure-stage-3 --cpus 2 --memory 3g \
  -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-stage-3
curl -f http://127.0.0.1:8080/health
```

The service listens on `PORT` and stores its SQLite database in `/data`. Its container
needs no outbound access. Use `docker restart exposure-stage-3` to restart the same
container with its stored state. To keep the database when replacing the container, mount
a named volume at `/data`.

The image starts empty. Seed teams, deployments and bearer credentials with
`POST /_test/reset`. Send a unique `Idempotency-Key` for each new authenticated mutation.
Test exports contain the service's credentials and are intended for local state transfer.
To continue a Stage 1 or Stage 2 fleet, send its unchanged export JSON to Stage 3 `POST /_test/import`.
Stage 1 packages become `plain`, earlier releases start without requirements, and earlier retry
responses retain their exact bodies. After importing a Stage 2 export, the highest accepted day
in that export is the earliest day available through `as_of`.

Open [the operations dashboard](http://127.0.0.1:8080/dashboard) and enter the ops token
from reset or import. The page, style and script come from this service.

Use `-e EXPOSURE_POLICY=reference` on `docker run` to select the Stage 3 starting policy.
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
EVIDENCE=$(mktemp -d /workspace/band-work/checks/r10/3/organizer.XXXXXX)
HOST_EVIDENCE="$EVIDENCE/host"
ISOLATED_EVIDENCE="$EVIDENCE/isolated"

.venv/bin/python -m harness run --track exposure --repo "$RESULT_REPO" --stage 3 --mode host --out "$HOST_EVIDENCE"
.venv/bin/python -m harness run --track exposure --repo "$RESULT_REPO" --stage 3 --mode isolated --out "$ISOLATED_EVIDENCE"
```
