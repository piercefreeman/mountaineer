#!/usr/bin/env bash
#
# Production-mode SSR load test against the ci_webapp fixture.
#
#   ./benchmarking/load_test.sh [workers] [requests] [concurrency...]
#
# /complex/{id}/ returns a fresh uuid4 on every render, so every request is an
# SSR cache miss. /detail/{id}/ returns identical render data each time, so it
# exercises the render cache hit path.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP_DIR="$ROOT/mountaineer/__tests__/fixtures/ci_webapp"
WORKERS="${1:-1}"
REQUESTS="${2:-2000}"
shift $(( $# < 2 ? $# : 2 ))
CONCURRENCY=(1 8 32)
[ "$#" -gt 0 ] && CONCURRENCY=("$@")
PORT="${PORT:-5099}"

cd "$APP_DIR"
export PYTHONPATH="$APP_DIR${PYTHONPATH:+:$PYTHONPATH}"
export ENVIRONMENT=production

if [ "${SKIP_BUILD:-0}" != "1" ]; then
  "$ROOT/.venv/bin/python" -c "from mountaineer.cli import handle_build; handle_build(webcontroller='ci_webapp.app:controller')" >/dev/null
fi

"$ROOT/.venv/bin/uvicorn" ci_webapp.main:app --port "$PORT" --workers "$WORKERS" \
  --log-level warning --no-access-log &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null; wait $SERVER_PID 2>/dev/null' EXIT

for _ in $(seq 100); do
  curl -sf "http://127.0.0.1:$PORT/detail/00000000-0000-0000-0000-000000000000/" >/dev/null && break
  sleep 0.1
done

run() {
  local label="$1" url="$2" c="$3"
  # Warm every worker before measuring
  ab -q -n $((WORKERS * 20)) -c "$WORKERS" "$url" >/dev/null 2>&1
  ab -q -n "$REQUESTS" -c "$c" "$url" 2>/dev/null | awk -v label="$label" -v c="$c" '
    /Requests per second/ { rps = $4 }
    /Failed requests/ { failed = $3 }
    /^  50%/ { p50 = $2 }
    /^  99%/ { p99 = $2 }
    END { printf "%-8s c=%-3s %9.1f req/s  p50=%4sms  p99=%4sms  failed=%s\n", label, c, rps, p50, p99, failed }'
}

echo "workers=$WORKERS requests=$REQUESTS"
for c in "${CONCURRENCY[@]}"; do
  run miss "http://127.0.0.1:$PORT/complex/00000000-0000-0000-0000-000000000000/" "$c"
done
for c in "${CONCURRENCY[@]}"; do
  run hit "http://127.0.0.1:$PORT/detail/00000000-0000-0000-0000-000000000000/" "$c"
done
