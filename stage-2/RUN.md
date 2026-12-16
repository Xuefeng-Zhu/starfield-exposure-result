# Exposure · Stage 2

From the directory containing this Dockerfile, run

```sh
docker build -t exposure-r5-s2 .
docker run -d --name exposure-r5-s2 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18511:8080 exposure-r5-s2
```

Wait for `curl -fsS http://127.0.0.1:18511/health` to return HTTP 200.
The service uses only the Python standard library and needs no outbound
network. State lives in /data inside the container. Use
`docker restart exposure-r5-s2` to restart with that state.
Restrict access to the test endpoints to trusted clients. Exports contain
sensitive history and a checksum for detecting corruption.

Open http://127.0.0.1:18511/dashboard and enter the ops token to read
the fleet. Dashboard assets are served from this container. An export from
stage 1 or 2 can be posted to `/_test/import` to replace the current state.
