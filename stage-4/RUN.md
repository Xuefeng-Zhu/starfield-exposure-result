# Exposure service

Use a Linux Docker host. From the repository root, change to `stage-3/`.
Run the following commands from that folder. The internal bridge lets the host reach the service while keeping the container offline.

```sh
docker build -t exposure-r3-3 .
docker network create --internal exposure-r3-3-local
docker run -d --name exposure-r3-3 --network exposure-r3-3-local --cpus 2 --memory 3g -e PORT=8189 -p 127.0.0.1:18083:8189 exposure-r3-3
```

To check readiness from the host, use the bridge IP. Docker can omit the published port on an internal network.

```sh
addr=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' exposure-r3-3)
curl --retry 10 --retry-connrefused --retry-delay 1 --fail --noproxy '*' "http://$addr:8189/health"
```

The service accepts a JSON fleet via `POST /_test/reset`. Keep this test network private. The unauthenticated export contains the entire event history, including credentials. Protect it like the database.

The SQLite journal under `/state` survives `docker restart exposure-r3-3`. Each valid keyed operation, including state refusals, commits before acknowledgment. Replaying the ordered journal rebuilds the same responses, dates and open exposures. Import validates the transfer checksum and replays the document in a separate fleet before replacing the journal transactionally.

To remove this instance and its data when finished, run `docker rm -f exposure-r3-3` and then `docker network rm exposure-r3-3-local`.

## Operations dashboard

Open `http://<bridge-IP>:8189/dashboard` using the address above. Enter the ops token from your reset and choose **Open fleet**. The filter limits the list to the first 50 matching exposures. Summary counts always cover the whole fleet. **Refresh** keeps the current filter.

Import a stage-1, stage-2 or stage-3 export with `POST /_test/import`. Stage-1 packages appear under `plain`. Retries of migrated operations return the original response shape, including prior refusals. New reads and new operations include ecosystem names.

## Dependencies and history

A release can include up to ten same-ecosystem requirements in `requires`.
Scans record installed versions even when some requirements are unmet.
Exposure rows include `via`, the names of top-level packages reaching the affected one.
Plans evaluate each deployment's proposed upgrades together.

To read historical records, append `?as_of=7` (or another accepted day)
to `/summary`, `/exposures` or `/deployments/{deployment_id}`.
Responses reflect all accepted operations through the end of that day.
For an import from stage 2, the earliest available day is the source's
highest accepted day. That boundary survives restarts and later transfers.
Newly reset fleets support history starting at day 0.
