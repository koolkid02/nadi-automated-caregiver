#!/usr/bin/env bash
# Run a script inside the app image with the repo folders bind-mounted, so the
# script can read data/ and write fixtures and .planning/ results on your disk.
#
# usage: bash scripts/probes/run.sh <script.py> [args]
#   e.g. bash scripts/probes/run.sh scripts/probes/probe_docai.py
#
# The key is never echoed here. Compose itself fills SARVAM_API_KEY from your
# local .env (see docker-compose.yml), so it is not read or printed by this script.
set -euo pipefail
cd "$(dirname "$0")/../.."

if [ "$#" -lt 1 ]; then
  echo "usage: bash scripts/probes/run.sh <script.py> [args]" >&2
  exit 2
fi
script="$1"
shift

docker compose run --rm -T --no-deps \
  -v "$PWD/app:/code/app" \
  -v "$PWD/data:/code/data" \
  -v "$PWD/scripts:/code/scripts" \
  -v "$PWD/.planning:/code/.planning" \
  nadi python "$script" "$@"
