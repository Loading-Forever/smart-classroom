#!/bin/bash
cd "$(dirname "$0")/.."
for f in .pid-broker .pid-backend .pid-gateway; do
  [ -f "$f" ] && kill "$(cat $f)" 2>/dev/null; rm -f "$f"
done
pkill -f run_broker.py 2>/dev/null; pkill -f "uvicorn app.main" 2>/dev/null; pkill -f "gateway/main.py" 2>/dev/null
echo stopped
