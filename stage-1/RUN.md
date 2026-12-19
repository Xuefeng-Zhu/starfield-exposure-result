# Exposure

From this directory, run

```sh
docker build -t exposure . && docker run --cpus=2 --memory=3g -e PORT=8080 -p 8080:8080 exposure
```

Wait for HTTP 200 from `GET /health` on port 8080. Use the test reset endpoint to initialize a fleet. The service uses only Python's standard library and needs no outbound connection. It writes its SQLite journal in /app. Restart the same container to retain its disk. Export and import a snapshot to move state between containers. Treat snapshots as confidential because they contain credentials.
