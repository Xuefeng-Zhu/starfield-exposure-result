# Exposure service

Use a Linux Docker host. From the repository root, change to `stage-2/`.
Run the following commands from that folder. The internal bridge lets the host reach the service while keeping the container offline.

```sh
docker build -t exposure-r3-2 .
docker network create --internal exposure-r3-2-local
docker run -d --name exposure-r3-2 --network exposure-r3-2-local --cpus 2 --memory 3g -e PORT=8188 -p 127.0.0.1:18082:8188 exposure-r3-2
```

To check readiness from the host, use the bridge IP. Docker can omit the published port on an internal network.

```sh
addr=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' exposure-r3-2)
curl --retry 10 --retry-connrefused --retry-delay 1 --fail --noproxy '*' "http://$addr:8188/health"
```

The service accepts a JSON fleet via `POST /_test/reset`. Keep this test network private. The unauthenticated export contains the entire event history, including credentials. Protect it like the database.

The SQLite journal under `/state` survives `docker restart exposure-r3-2`. Each valid keyed operation, including state refusals, commits before acknowledgment. Replaying the ordered journal rebuilds the same responses, dates and open exposures. Import validates the transfer checksum and replays the document in a separate fleet before replacing the journal transactionally.

To remove this instance and its data when finished, run `docker rm -f exposure-r3-2` and then `docker network rm exposure-r3-2-local`.

## Operations dashboard

Open \`http://<bridge-IP>:8188/dashboard\` using the address above. Enter the ops token from your reset and choose **Open fleet**. The filter limits the list to the first 50 matching exposures. Summary counts always cover the whole fleet. **Refresh** keeps the current filter.

Import a stage-1 or stage-2 export with \`POST /_test/import\`. Stage-1 packages appear under \`plain\`. Retries of migrated operations return the original response shape, including prior refusals. New reads and new operations include ecosystem names.
