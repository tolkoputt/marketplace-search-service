#!/bin/bash

set -euo pipefail

uv run alembic upgrade head

pids=()
cleanup() {
  kill "${pids[@]}" 2>/dev/null || true
  wait "${pids[@]}" 2>/dev/null || true
}
trap cleanup TERM INT

uv run python -m bin.api &
pids+=($!)
uv run python -m bin.consumer &
pids+=($!)

set +e
wait -n "${pids[@]}"
status=$?
set -e
cleanup
exit "$status"
