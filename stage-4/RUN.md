# Exposure

From this directory, run

```sh
docker build -t exposure . && docker run --cpus=2 --memory=3g -e PORT=8080 -p 8080:8080 exposure
```

Wait for HTTP 200 at `GET /health`. Initialize with `POST /_test/reset`.
The service uses only Python's standard library and needs no outbound connection.
Keep the container when restarting it. Its SQLite journal lives in
`/app/exposure.db` and includes the initial state and keyed requests in commit order.
For transfer to a new container, POST the JSON from `/_test/export` unchanged to
`/_test/import`. Keep the export private because it includes credentials.
Expose the test endpoints only inside a trusted environment.

Open [the dashboard](http://localhost:8080/dashboard) in Chromium and enter
the operations token from the reset. The page uses local assets only. Change
the ecosystem filter to narrow the first 50 exposures. Refresh updates both
the summary and the filtered rows.

A Stage 1 export can be imported directly. Omitted ecosystems are plain.
The service retains original response bytes for earlier idempotency keys.

A Stage 2 export also works directly. Its highest accepted day becomes the
earliest permitted historical query, even after subsequent exports or restarts.
Use `?as_of=DAY` on the summary, exposures or a deployment to read the last
state recorded that day. Only scans change the installed dependency graph.

Stage 3 exports retain historical reads. Their highest accepted day becomes
the earliest allowed scan date and the earliest value for `known`.
By default, earlier days include all corrections received so far. On summary
and exposures, add `&known=DAY` to an `as_of` query to limit corrections to
those received through that day. An accepted risk still appears in the list
and open count. Its weight stays zero through the last day of acceptance.
