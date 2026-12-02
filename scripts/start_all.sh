#!/bin/bash
# 一键启动原型：broker -> 后端 -> 网关（前端另开终端 npm run dev）。
# 用法：bash scripts/start_all.sh [SCENARIO]
#   SCENARIO：normal（默认）/ co2-high / light-low / smoke / empty
#   课前准备演示加速：PREP_DEMO_MINUTES=1 bash scripts/start_all.sh
# Python 选择顺序：环境变量 PY > 本仓库 .venv > 开发机 venv > 系统 python。
# 在自己电脑上：先 python -m venv .venv && .venv/bin/pip install -r requirements.txt
# （Windows：.venv\Scripts\pip install -r requirements.txt，用 Git Bash 跑本脚本），
# 再直接跑本脚本即可；也可以显式指定：PY=.venv/bin/python bash scripts/start_all.sh
set -e
cd "$(dirname "$0")/.."
if [ -z "${PY:-}" ]; then
  if [ -x ".venv/bin/python" ]; then PY=".venv/bin/python";
  elif [ -x ".venv/Scripts/python.exe" ]; then PY=".venv/Scripts/python.exe";
  elif [ -x "$HOME/workspace/.venvs/smart-classroom/bin/python" ]; then PY="$HOME/workspace/.venvs/smart-classroom/bin/python";
  else PY="python"; fi
fi
# PY 含 / 时转成绝对路径：后端启动要先 cd platform，相对路径在那里会失效
# （Windows 上 .venv/Scripts/python.exe 就是这么断掉的）。
case "$PY" in
  */*) PY="$(cd "$(dirname "$PY")" && pwd)/$(basename "$PY")" ;;
esac
SCENARIO="${1:-${SCENARIO:-normal}}"
"$PY" scripts/run_broker.py > logs-broker.txt 2>&1 &
echo $! > .pid-broker
sleep 2
(cd platform && exec "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 > ../logs-backend.txt 2>&1) &
echo $! > .pid-backend
sleep 9
SCENARIO="$SCENARIO" "$PY" -m gateway.main > logs-gateway.txt 2>&1 &
echo $! > .pid-gateway
sleep 2
echo "broker(18883) / backend(8000) / gateway(SCENARIO=$SCENARIO) started."
echo "logs: logs-broker.txt logs-backend.txt logs-gateway.txt"
echo "frontend: cd frontend && npm install && npm run dev  (http://127.0.0.1:5173)"
echo "demo accounts: admin/admin123, teacher/teacher123, student/student123"
