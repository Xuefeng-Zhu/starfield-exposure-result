# Run

Build and start (no manual steps, no network at runtime):

```sh
docker build -t toy-stage1 .
docker run --rm -p 8080:8080 -e PORT=8080 toy-stage1
```

The service binds `0.0.0.0:$PORT` (default 8080). Verify:

```sh
curl localhost:8080/health
curl localhost:8080/counter
curl -X POST localhost:8080/counter/increment
curl -X POST -H 'Content-Type: application/json' -d '{"value":7}' localhost:8080/_test/reset
```
