# Run
Build: `docker build -t exposure-stage1 .`
Start: `docker run --rm -e PORT=8000 -p 8000:8000 exposure-stage1`
Health: `curl localhost:8000/health`
State is persisted in the container filesystem (SQLite WAL, synchronous FULL) at `/app/data/state.db`, surviving container restart.
