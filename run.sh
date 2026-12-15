#!/bin/bash

set -e

uv run alembic upgrade head

uv run python -m bin.api &
PID_api=$!
uv run python -m bin.consumer &
PID_consumer=$!

wait $PID_api $PID_consumer