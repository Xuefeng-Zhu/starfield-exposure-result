# Exposure · Stage 4

From the directory containing this Dockerfile, run

```sh
docker build -t exposure-r5-s4 .
docker run -d --name exposure-r5-s4 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18621:8080 exposure-r5-s4
```

Wait for `curl -fsS http://127.0.0.1:18621/health` to return HTTP 200.
The service uses only the Python standard library and needs no outbound
network. State lives in /data inside the container. Use
`docker restart exposure-r5-s4` to restart with that state.
Restrict access to the test endpoints to trusted clients. Exports contain
sensitive history and a checksum for detecting corruption.

Open http://127.0.0.1:18621/dashboard and enter the ops token to read
the fleet. Dashboard assets are served from this container. An export from
stage 1, 2, 3 or 4 can be posted to `/_test/import` to replace the current state.

The deployments, exposures and summary reads accept `as_of` for the
end of a day. After a stage 2 import, the earliest available day is
the exported day. A direct stage 1 import retains the complete history.

To see what was known about a past day before corrections, request
`/exposures?as_of=10&known=12` or `/summary?as_of=10&known=12` with
the appropriate bearer token. Omit `known` to include all corrections.
A stage 3 import sets the earliest allowed knowledge day and scan day
to its exported day. Any existing limit on `as_of` remains separate.
