#!/bin/bash
# 停止 start_all.sh 启动的全部进程（另需手动停前端 npm run dev）。
cd "$(dirname "$0")/.."
for f in .pid-broker .pid-gateway; do
  [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null; rm -f "$f"
done
pkill -f "uvicorn app.ma[in]" 2>/dev/null
pkill -f "run_broker.p[y]" 2>/dev/null
pkill -f "gateway.mai[n]" 2>/dev/null
sleep 1
echo stopped
