#!/usr/bin/env bash
# 实验四自动化测试统一入口：组件 + API 功能/等价类 + 性能/并发小测。
# 隔离临时 SQLite 与随机端口（uvicorn/amqtt），不碰现有 data 与 8000/18883。
# 结果写 tests/results/latest.json；失败时退出码非 0。
set -u
cd "$(dirname "$0")/.." || exit 1
if [ -n "${PYTHON:-}" ]; then
  PY="$PYTHON"
elif [ -x "$HOME/workspace/.venvs/smart-classroom/bin/python" ]; then
  PY="$HOME/workspace/.venvs/smart-classroom/bin/python"
else
  PY="python3"
fi
export PYTHONDONTWRITEBYTECODE=1
exec "$PY" tests/run_all.py "$@"
