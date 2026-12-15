# Run

```sh
docker build -t toy-stage1 .
docker run --rm -p 8080:8080 -e PORT=8080 toy-stage1
```

No manual steps. Service listens on 0.0.0.0:$PORT (default 8080).
