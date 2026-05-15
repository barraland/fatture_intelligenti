#!/usr/bin/env bash
# Avvia FatturaSmart in background.
# Uso: ./start.sh    poi apri http://localhost:8000

set -euo pipefail
cd "$(dirname "$0")"

VENV="/home/sommojames/langgraph_env"
PID_FILE=".uvicorn.pid"
LOG_FILE="logs/server.log"
HOST="0.0.0.0"
PORT="8000"

if [[ ! -f "$VENV/bin/activate" ]]; then
  echo "[ERR] venv non trovato in $VENV" >&2
  exit 1
fi

# Se c'è già un server attivo (da PID file o orfano), lo fermo prima.
# Delego a stop.sh che usa un matching robusto.
./stop.sh >/dev/null 2>&1 || true
sleep 1

mkdir -p logs data

# shellcheck disable=SC1091
source "$VENV/bin/activate"

echo "[..] Applico migrazioni Alembic..."
alembic upgrade head

echo "[..] Avvio uvicorn su http://$HOST:$PORT ..."
nohup uvicorn src.main:app --host "$HOST" --port "$PORT" --reload \
  >> "$LOG_FILE" 2>&1 &
NEW_PID=$!
echo "$NEW_PID" > "$PID_FILE"

sleep 2
if kill -0 "$NEW_PID" 2>/dev/null; then
  echo ""
  echo "[OK] Server attivo (PID $NEW_PID)"
  echo "     URL:  http://localhost:$PORT"
  echo "     Log:  tail -f $(pwd)/$LOG_FILE"
  echo "     Stop: ./stop.sh"
else
  echo "[ERR] uvicorn non si e' avviato. Ultime righe di log:" >&2
  tail -30 "$LOG_FILE" >&2
  rm -f "$PID_FILE"
  exit 1
fi
