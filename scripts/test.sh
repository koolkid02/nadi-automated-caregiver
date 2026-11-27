#!/usr/bin/env bash
# Run pytest inside the app image, in demo mode (no keys), never touching the dev volume.
set -euo pipefail
cd "$(dirname "$0")/.."

# An exported empty value beats anything in a local .env for Compose interpolation.
export SARVAM_API_KEY=

docker compose build -q nadi
docker compose run --rm -T --no-deps \
  -e SARVAM_API_KEY= \
  -e NADI_SCHEDULER_ENABLED=false \
  nadi python -m pytest "$@"
