#!/usr/bin/env bash
# End-to-end Compose smoke in an isolated project (nadi-smoke, port 8765, no key).
# Never touches the developer's own nadi-data volume; tears everything down with -v.
set -euo pipefail
cd "$(dirname "$0")/.."

export SARVAM_API_KEY=
export APP_PORT=8765
PROJECT=nadi-smoke
BASE="http://127.0.0.1:${APP_PORT}"

cleanup() {
  docker compose -p "$PROJECT" down -v >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker compose -p "$PROJECT" up -d --build --wait

echo "check: /health"
curl -fsS "$BASE/health" | grep -q '"ok"'

echo "check: /api/capabilities"
caps=$(curl -fsS "$BASE/api/capabilities")
echo "$caps" | grep -q 'demo mode'
test "$(echo "$caps" | grep -o '"mode":"demo"' | wc -l | tr -d ' ')" = "4"

echo "check: GET /"
curl -fsS "$BASE/" | grep -q 'id="mode-badge"'

echo "check: PUT /api/patient"
curl -fsS -X PUT "$BASE/api/patient" \
  -H 'Content-Type: application/json' \
  -d '{"name":"Smoke Test","phone":"9876543210","language":"en","caregiver_name":"Care Giver","caregiver_phone":"9123456780"}' \
  >/dev/null

echo "restart the container"
docker compose -p "$PROJECT" restart nadi
docker compose -p "$PROJECT" up -d --wait

echo "check: profile survived the restart"
curl -fsS "$BASE/api/patient" | grep -q 'Smoke Test'

echo "SMOKE OK"
