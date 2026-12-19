# Exposure

From this directory, run

```sh
docker build -t exposure . && docker run --cpus=2 --memory=3g -e PORT=8080 -p 8080:8080 exposure
```

Wait for HTTP 200 from `GET /health` on port 8080. Use the test reset endpoint to initialize a fleet. The service uses only Python's standard library and needs no outbound connection. It writes its SQLite journal in /app. Restart the same container to retain its disk. Export and import a snapshot to move state between containers. Treat snapshots as confidential because they contain credentials.

Open [the operations dashboard](http://localhost:8080/dashboard) and enter the ops token
from the fleet reset. Credentials stay in the current page. Refresh retrieves the current
summary and up to 50 matching exposures.

## Reading past state

Use `as_of` on a deployment, exposures or summary to read the final state of
a day. For example, `GET /summary?as_of=7` reports the risk on day 7 after
all accepted changes for that day. A reset starts history on day zero.

Release records include up to ten requirements. Plans can move related
packages together. The `via` list on each exposure names every top-level
package that can reach it through the installed dependency graph.

## Moving a fleet

Send the complete JSON response from the original service's `GET /_test/export`
to `POST /_test/import` on the destination. A 204 replaces the fleet. A failed
import leaves existing records intact.

For a Stage 1 or Stage 2 snapshot, the highest accepted day is the earliest
readable day. Later changes, restarts and transfers retain that boundary.
Stage 1 packages become plain and Stage 2 packages keep their ecosystem.
Neither has declared requirements. Retries preserve the original responses.
Native snapshots retain the service's existing history, including the
earliest readable day.
