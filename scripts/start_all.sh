#!/bin/bash
# 一键启动原型：broker -> 后端 -> 网关（前端另开终端 npm run dev）。
# 用法：bash scripts/start_all.sh [SCENARIO]
#   SCENARIO：normal（默认）/ co2-high / light-low / smoke / empty
#   课前准备演示加速：PREP_DEMO_MINUTES=1 bash scripts/start_all.sh
set -e
cd "$(dirname "$0")/.."
PY=~/workspace/.venvs/smart-classroom/bin/python
SCENARIO="${1:-${SCENARIO:-normal}}"
$PY scripts/run_broker.py > logs-broker.txt 2>&1 &
echo $! > .pid-broker
sleep 2
(cd platform && ~/workspace/.venvs/smart-classroom/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 > ../logs-backend.txt 2>&1 &)
sleep 9
SCENARIO="$SCENARIO" $PY -m gateway.main > logs-gateway.txt 2>&1 &
echo $! > .pid-gateway
sleep 2
echo "broker(18883) / backend(8000) / gateway(SCENARIO=$SCENARIO) started."
echo "logs: logs-broker.txt logs-backend.txt logs-gateway.txt"
echo "frontend: cd frontend && npm install && npm run dev  (http://127.0.0.1:5173)"
echo "demo accounts: admin/admin123, teacher/teacher123, student/student123"
