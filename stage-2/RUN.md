# Exposure

From this directory, run

```sh
docker build -t exposure . && docker run --cpus=2 --memory=3g -e PORT=8080 -p 8080:8080 exposure
```

Wait for HTTP 200 from `GET /health` on port 8080. Use the test reset endpoint to initialize a fleet. The service uses only Python's standard library and needs no outbound connection. It writes its SQLite journal in /app. Restart the same container to retain its disk. Export and import a snapshot to move state between containers. Treat snapshots as confidential because they contain credentials.

Open [the operations dashboard](http://localhost:8080/dashboard) and enter the ops token
from the fleet reset. Credentials stay in the current page. Refresh retrieves the current
summary and up to 50 matching exposures.

To migrate from Stage 1, send the complete JSON response from its `GET /_test/export`
as the body of `POST /_test/import` to the new container. A 204 replaces the fleet.
Previously completed requests retain their exact responses, including any older record
shapes. Fresh reads identify old packages as plain.
