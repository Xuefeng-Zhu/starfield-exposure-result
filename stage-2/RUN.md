# Exposure · Stage 2

Default policy: tuned

The planner groups non-plain upgrades by target version and ranks the groups by risk reduction and maintenance windows. Spare capacity can go toward preventive upgrades that leave the package clear of known advisories.

Run these commands from the directory containing this file. Docker is the only prerequisite.

```sh
docker build -t exposure-r11:stage-2 . &&
docker run -d --name exposure-r11-stage-2 --cpus 2 --memory 3g -p 127.0.0.1:8080:8080 -e PORT=8080 exposure-r11:stage-2
```

Check readiness with `curl -f http://127.0.0.1:8080/health`. Change both occurrences in the port mapping and the `PORT` value if needed. The service has no outbound connections. To use the §14 starting policy explicitly, add `-e EXPOSURE_POLICY=reference` before the image name.

The process starts empty. Initialize it with `POST /_test/reset` or restore a Stage 1 or Stage 2 `GET /_test/export` response with `POST /_test/import`. Keep test endpoints on an isolated network. Exports contain credentials, with a checksum for corruption detection.

Open [the dashboard](http://127.0.0.1:8080/dashboard) and enter the ops token from your reset. The overview covers the whole fleet. The ecosystem filter applies to the first 50 matching exposures. Refresh keeps both the token and filter in the current page. Reload the page to clear the session.

`docker restart exposure-r11-stage-2` keeps the SQLite journal in `/data`. The service commits each command and retry result together before responding. Removing the container removes its writable layer. To keep data across replacements, add `-v exposure-r11-stage-2-data:/data` to the run command on the first and subsequent launches. Use one service process per data directory.

For local development, Python 3.12+ with the standard library suffices.

```sh
PORT=8080 DATA_DIR=./data python server.py
```
