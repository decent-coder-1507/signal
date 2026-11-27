#!/bin/sh
# Rebuild and restart SIGNAL's app containers, then seed config changes (new sources, routines).
# Runs detached inside Alpine so a dropped wsl.exe connection can't kill it: log in /tmp/signal-deploy.log.
cd "$(dirname "$0")/.." || exit 1
{
  echo "deploy start $(date -Iseconds)"
  docker compose --profile full build api worker scheduler web &&
  docker compose --profile full up -d --no-deps api worker scheduler web &&
  sleep 20 &&
  docker compose exec -T api uv run --no-sync python -m signal_core.cli seed &&
  echo "DEPLOY_DONE $(date -Iseconds)" || echo "DEPLOY_FAILED $(date -Iseconds)"
} > /tmp/signal-deploy.log 2>&1
