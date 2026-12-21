#!/usr/bin/env bash
set -e

uvicorn backend:app --host 127.0.0.1 --port 8000 --workers 1 &
BACKEND_PID=$!

for i in $(seq 1 25); do
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo "ERROR: FastAPI backend exited unexpectedly."
    exit 1
  fi
  if python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" 2>/dev/null; then
    break
  fi
  sleep 1
done

exec gunicorn frontend:app \
  --bind "0.0.0.0:${PORT:-7860}" \
  --workers 1 \
  --threads 4 \
  --timeout 90
