#!/usr/bin/env bash
# Ferma FatturaSmart.
# Uso: ./stop.sh

set -euo pipefail
cd "$(dirname "$0")"

PID_FILE=".uvicorn.pid"
killed_any=0

_kill_tree() {
  local pid="$1"
  # Killa figli prima del parent (utile per uvicorn --reload)
  local children
  children=$(pgrep -P "$pid" 2>/dev/null || true)
  for c in $children; do
    _kill_tree "$c"
  done
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    for _ in 1 2 3 4 5; do
      kill -0 "$pid" 2>/dev/null || return 0
      sleep 0.3
    done
    kill -9 "$pid" 2>/dev/null || true
  fi
}

# 1. PID file (caso normale: lanciato via ./start.sh)
if [[ -f "$PID_FILE" ]]; then
  PID=$(cat "$PID_FILE")
  if kill -0 "$PID" 2>/dev/null; then
    echo "[..] Fermo uvicorn (PID $PID e figli)..."
    _kill_tree "$PID"
    killed_any=1
  fi
  rm -f "$PID_FILE"
fi

# 2. Fallback: trova uvicorn per nome processo esatto (non per cmdline)
# Uso 'pgrep -x uvicorn' che fa match su /proc/<pid>/comm = "uvicorn"
# In questo modo NON matcho mai bash/script che CONTENGONO la parola "uvicorn".
ORFANI=$(pgrep -x uvicorn 2>/dev/null || true)
for pid in $ORFANI; do
  # Verifico che sia davvero la nostra app leggendo la cmdline
  if grep -q "src.main:app" "/proc/$pid/cmdline" 2>/dev/null; then
    echo "[..] Killo processo residuo PID $pid"
    _kill_tree "$pid"
    killed_any=1
  fi
done

if [[ "$killed_any" -eq 1 ]]; then
  echo "[OK] Server fermato."
else
  echo "[OK] Nessun server attivo."
fi
