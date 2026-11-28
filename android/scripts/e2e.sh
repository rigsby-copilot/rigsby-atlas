#!/usr/bin/env bash
# End-to-end test of the phone's upload code against a real `city-explorer serve`.
#
# Starts a throwaway server (temporary database, random token, its own port) so your real ride
# history is never touched, runs CityExplorerE2ETest against it, then stops the server.
# Needs the road network built once with `uv run city-explorer download-network`.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
repo="$(cd "$here/.." && pwd)"
port="${PORT:-8765}"
work="$(mktemp -d)"
token="e2e-$(openssl rand -hex 12)"
trap 'kill "${server:-}" 2>/dev/null || true; rm -rf "$work"' EXIT

echo "Starting City Explorer on port $port (database in $work)…"
(cd "$repo" && CITY_EXPLORER_DB_PATH="$work/e2e.db" CITY_EXPLORER_TOKEN="$token" \
    uv run city-explorer serve --host 127.0.0.1 --port "$port" >"$work/server.log" 2>&1) &
server=$!

for _ in $(seq 1 120); do
    curl -fs "http://127.0.0.1:$port/health" >/dev/null 2>&1 && break
    kill -0 "$server" 2>/dev/null || { cat "$work/server.log"; exit 1; }
    sleep 0.5
done
curl -fs "http://127.0.0.1:$port/health" >/dev/null || { echo "server did not start"; cat "$work/server.log"; exit 1; }

cd "$here"
CITY_EXPLORER_E2E_URL="http://127.0.0.1:$port" CITY_EXPLORER_E2E_TOKEN="$token" \
    ./gradlew --no-daemon :app:testDebugUnitTest --tests '*CityExplorerE2ETest' --rerun-tasks
