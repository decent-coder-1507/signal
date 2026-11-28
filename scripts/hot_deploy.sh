#!/bin/sh
# Copy the current Python code and config into the running api/worker/scheduler containers and restart them.
# For when a full image rebuild isn't possible (no network) or too slow. Editable installs pick the files up.
# `--recreate` first recreates the containers (to re-read .env), then copies the code in.
cd "$(dirname "$0")/.." || exit 1
[ "$1" = "--recreate" ] && docker compose --profile full up -d --no-deps --force-recreate api worker scheduler
for c in api worker scheduler; do
  n="signal-$c-1"
  docker cp packages/core/signal_core "$n:/app/packages/core/" &&
  docker cp apps/api/signal_api "$n:/app/apps/api/" &&
  docker cp apps/worker/signal_worker "$n:/app/apps/worker/" &&
  docker cp apps/scheduler/signal_scheduler "$n:/app/apps/scheduler/" &&
  docker cp config "$n:/app/" && docker cp prompts "$n:/app/" || { echo "copy to $n failed"; exit 1; }
done
docker restart signal-api-1 signal-worker-1 signal-scheduler-1 >/dev/null && echo "hot deploy done"
