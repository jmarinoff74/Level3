#!/usr/bin/env bash
# Restart the agent-orchestrator backend cleanly.
#
# A hot reload can leave an orphaned uvicorn worker holding port 8000 while the
# parent never returns, which shows up as request timeouts and dead chat. Those
# orphans run as `python3 -c from multiprocessing.spawn ...`, so killing by the
# module name alone misses them — match the venv path instead.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${CHAT_PORT:-8000}"
CA="${SSL_CERT_FILE:-$HOME/.certs/takeda-ca-bundle.pem}"

echo "Stopping backend..."
pkill -9 -f "central_reporting_agent.dev_server"                >/dev/null 2>&1
pkill -9 -f "uv run --all-packages"                             >/dev/null 2>&1
# Orphaned reloader workers: any process from this repo's venv on the port.
for pid in $(lsof -nP -iTCP:"${PORT}" -sTCP:LISTEN -t 2>/dev/null); do
  kill -9 "$pid" >/dev/null 2>&1 && echo "  killed orphan ${pid} on port ${PORT}"
done

for _ in $(seq 1 20); do
  lsof -nP -iTCP:"${PORT}" -sTCP:LISTEN -t >/dev/null 2>&1 || break
  sleep 0.25
done

if [ -f "$CA" ]; then
  export SSL_CERT_FILE="$CA" REQUESTS_CA_BUNDLE="$CA"
else
  echo "  note: CA bundle not found at $CA — outbound TLS (OpenAI) may fail"
fi

echo "Starting backend on port ${PORT}..."
cd "$REPO"
exec uv run --all-packages python -m central_reporting_agent.dev_server
