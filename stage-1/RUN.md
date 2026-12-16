# Exposure Stage 1

From this directory, build and start the service with Docker.

```sh
docker build -t exposure-stage-1 .
docker run -d --name exposure-stage-1 --cpus 2 --memory 3g \
  -e PORT=8080 -p 127.0.0.1:8080:8080 exposure-stage-1
curl -f http://127.0.0.1:8080/health
```

The service listens on `PORT` and stores its SQLite database in `/data`. Its container
needs no outbound access. Use `docker restart exposure-stage-1` to restart the same
container with its stored state. To keep the database when replacing the container, mount
a named volume at `/data`.

The image starts empty. Seed teams, deployments and bearer credentials with
`POST /_test/reset`. Send a unique `Idempotency-Key` for each new authenticated mutation.
Test exports contain the service's credentials and are intended for local state transfer.

Use `-e EXPOSURE_POLICY=reference` on `docker run` to select the Stage 1 starting policy.
Use `-e EXPOSURE_POLICY=alternative` to evaluate the alternative. Omitting the variable
uses the default declared in `policy.py`.

For development with Python 3.12, run `EXPOSURE_DATA=./data PORT=8080 python server.py`.
The service uses the standard library.
