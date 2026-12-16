# Exposure

From the directory containing this Dockerfile, run

```sh
docker build -t exposure-r5-s1 .
docker run -d --name exposure-r5-s1 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18501:8080 exposure-r5-s1
```

Wait for `curl -fsS http://127.0.0.1:18501/health` to return HTTP 200.
The service uses only the Python standard library and needs no outbound
network. State lives in /data inside the container. Use
`docker restart exposure-r5-s1` to restart with that state.
Restrict access to the test endpoints to trusted clients. Exports contain
sensitive history and a checksum for detecting corruption.
