# Exposure · Stage 4

Default policy: tuned

The planner groups non-plain upgrades by target version and ranks the groups by risk reduction and maintenance windows. It checks incoming and outgoing requirements against the combined result, adding supporting upgrades when needed. Spare capacity can go toward preventive upgrades that leave the package clear of known advisories.

Run these commands from the directory containing this file. Docker is the only prerequisite.

```sh
docker build -t exposure-r11:stage-4 . &&
docker run -d --name exposure-r11-stage-4 --cpus 2 --memory 3g -p 127.0.0.1:8080:8080 -e PORT=8080 exposure-r11:stage-4
```

Check readiness with `curl -f http://127.0.0.1:8080/health`. Change both occurrences in the port mapping and the `PORT` value if needed. The service has no outbound connections. To use the Stage 4 starting policy, add `-e EXPOSURE_POLICY=reference` before the image name. It skips accepted exposures. Neither policy changes a deployment. Only scans update installed versions.

The process starts empty. Initialize it with `POST /_test/reset` or restore a Stage 1, Stage 2, Stage 3 or Stage 4 `GET /_test/export` response with `POST /_test/import`. Keep test endpoints on an isolated network. Exports contain credentials, with a checksum for corruption detection.

For an end-of-day view, add `?as_of=4` (or another day up to the current day) to `/summary`, `/exposures` or `/deployments/{deployment_id}`. Late scans and exploit reports can revise earlier results. On summary and exposure reads, add `&known=7` to see only what was known by day 7. A Stage 2 import sets the first available `as_of` to the day of that snapshot. A Stage 3 import sets the earliest scan and `known` day to the day of its snapshot. These limits survive restarts and subsequent transfers.

Exposure records include `via`, the top-level packages that link to the affected package through requirements. Active acceptances appear as `accepted_until` and keep the exposure open at zero risk through that day. The dashboard continues to show its exploitation status.

Open [the dashboard](http://127.0.0.1:8080/dashboard) and enter the ops token from your reset. The overview covers the whole fleet. The ecosystem filter applies to the first 50 matching exposures. Refresh keeps both the token and filter in the current page. Reload the page to clear the session.

`docker restart exposure-r11-stage-4` keeps the SQLite journal in `/data`. The service commits each command and retry result together before responding. Removing the container removes its writable layer. To keep data across replacements, add `-v exposure-r11-stage-4-data:/data` to the run command on the first and subsequent launches. Use one service process per data directory.

For local development, Python 3.12+ with the standard library suffices.

```sh
PORT=8080 DATA_DIR=./data python server.py
```
