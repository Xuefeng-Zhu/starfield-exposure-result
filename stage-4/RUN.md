# Exposure

From this directory, run

```sh
docker build -t exposure . && docker run --cpus=2 --memory=3g -e PORT=8080 -p 8080:8080 exposure
```

Wait for HTTP 200 from `GET /health` on port 8080. Use the test reset endpoint to initialize a fleet. The service uses only Python's standard library and needs no outbound connection. It writes its SQLite journal in /app. Restart the same container to retain its disk. Export and import a snapshot to move state between containers. Treat snapshots as confidential because they contain credentials.

Open [the operations dashboard](http://localhost:8080/dashboard) and enter the ops token
from the fleet reset. Credentials stay in the current page. Refresh retrieves the current
summary and up to 50 matching exposures. When a team has accepted risk,
the deployment cell shows the last day covered by that acceptance.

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

For Stage 1 and Stage 2 snapshots the highest accepted day becomes the
earliest readable day. Stage 1 packages become plain. Stage 2 packages
keep their ecosystems. Neither format has declared requirements.

A Stage 3 snapshot retains its readable history, including any earlier
migration boundary. Its highest accepted day becomes the earliest date for
new scans and for the knowledge cutoff described below. Restarts and
native transfers retain these boundaries and prior responses.

## Corrected history

A scan may arrive up to fourteen days late. The service inserts it after
previous events on the scan day and keeps subsequent scans in place.
A plan alone never changes what a deployment runs.

An ordinary historical read includes the latest corrections. On summary
and exposures, add a knowledge date to use just the information received
through that date. For example, `GET /summary?as_of=7&known=9` excludes
a scan for day 6 first received when the fleet was on day 10.

Severity on the day read determines the deadline from the opening day.
Risk acceptance keeps exposures visible and removes their weight and
overdue status through the last accepted day, inclusive.
