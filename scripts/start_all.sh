#!/bin/bash
# 一键启动原型：broker -> 后端 -> 网关（前端另开终端 npm run dev）
set -e
cd "$(dirname "$0")/.."
PY=~/workspace/.venvs/smart-classroom/bin/python
$PY scripts/run_broker.py > logs-broker.txt 2>&1 &
echo $! > .pid-broker
sleep 2
cd platform && ~/workspace/.venvs/smart-classroom/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 > ../logs-backend.txt 2>&1 &
echo $! > ../.pid-backend
cd ..
sleep 2
$PY gateway/main.py > logs-gateway.txt 2>&1 &
echo $! > .pid-gateway
sleep 1
echo "broker/backend/gateway started. logs: logs-broker.txt logs-backend.txt logs-gateway.txt"
echo "frontend: cd frontend && npm install && npm run dev  (http://127.0.0.1:5173)"
