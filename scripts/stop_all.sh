#!/bin/bash
# 停止 start_all.sh 启动的全部进程（另需手动停前端 npm run dev）。
cd "$(dirname "$0")/.."
for f in .pid-broker .pid-backend .pid-gateway; do
  [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null; rm -f "$f"
done
# Git Bash（Windows）没有 pkill：有才用，没有就跳过，不报错。
if command -v pkill >/dev/null 2>&1; then
  pkill -f "uvicorn app.ma[in]" 2>/dev/null
  pkill -f "run_broker.p[y]" 2>/dev/null
  pkill -f "gateway.mai[n]" 2>/dev/null
fi
sleep 1
echo stopped
