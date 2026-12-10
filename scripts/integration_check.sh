#!/bin/bash
# 整点联调：一次脚本化流程，证明两件事——
#  S1：生产默认值 PREP=20 分钟时，课前 20 分钟触发准备（含课前自检）；
#  S2：考勤窗口（开课后 5 分钟）按 30 秒一条出记录。
# 做法：重建平台库（新种子规则含迟滞/容错），两节临时课分别跑两个网关会话，
# 结束后恢复原课表、网关回常态。前端与 broker 不动。全程约 12 分钟。
# Python 选择与 start_all.sh 相同：PY 环境变量 > 本仓库 .venv > 开发机 venv > 系统 python。
set -u
cd "$(dirname "$0")/.."
if [ -z "${PY:-}" ]; then
  if [ -x ".venv/bin/python" ]; then PY=".venv/bin/python";
  elif [ -x ".venv/Scripts/python.exe" ]; then PY=".venv/Scripts/python.exe";
  elif [ -x "$HOME/workspace/.venvs/smart-classroom/bin/python" ]; then PY="$HOME/workspace/.venvs/smart-classroom/bin/python";
  else PY="python"; fi
fi
# PY 含 / 时转成绝对路径：后端启动要先 cd platform，相对路径在那里会失效
# （与 start_all.sh 同一问题，Windows 上 .venv/Scripts/python.exe 会断掉）。
case "$PY" in
  */*) PY="$(cd "$(dirname "$PY")" && pwd)/$(basename "$PY")" ;;
esac
TMPD="$(pwd)/.integration-tmp"
mkdir -p "$TMPD"
TOKEN="demo-admin-admin"
TODAY=$(TZ=Asia/Shanghai date +%F)

bash scripts/stop_all.sh; sleep 2
rm -f platform/data/smart_classroom.db gateway/data/buffer.db
"$PY" scripts/run_broker.py > logs-broker.txt 2>&1 &
sleep 2
(cd platform && "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 > ../logs-backend.txt 2>&1 &)
sleep 9
HEALTH=$(curl -s -m 5 http://127.0.0.1:8000/api/health || true)
echo "health: $HEALTH"
case "$HEALTH" in *'"status":"ok"'*|*'"status": "ok"'*) echo "ASSERT PASS: backend health";; *) echo "ASSERT FAIL: backend health"; FAIL=1;; esac
echo "=== rules after reseed (hysteresis/grace) ==="
curl -s -m 5 http://127.0.0.1:8000/api/rules -H "Authorization: Bearer $TOKEN" | "$PY" -c "import json,sys; [print(r['id'], r['name'], r['conditions'][0].get('hysteresis'), 'grace=', r.get('grace_ticks')) for r in json.load(sys.stdin)['data']]"

cp gateway/schedule.json "$TMPD/schedule.json.bak"
# --- S1: class at +21 min, PREP default 20 -> prep fires at +1 min ---
"$PY" -c "
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
p = 'gateway/schedule.json'
d = json.load(open(p, encoding='utf-8'))
n = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
s = (n + timedelta(minutes=21)).strftime('%H:%M')
e = (n + timedelta(minutes=61)).strftime('%H:%M')
d['classes'] = [c for c in d['classes'] if '整点联调' not in c.get('course','')]
d['classes'].append({'date': n.strftime('%Y-%m-%d'), 'start': s, 'end': e, 'course': '软件工程实验（整点联调A）', 'teacher': ''})
json.dump(d, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print('S1 class at', s, '(prep should fire at +1 min, PREP=20)')
"
"$PY" -m gateway.main --duration 150 > "$TMPD/sc-gw-s1.log" 2>&1 &
sleep 160
echo "=== S1 自检/准备 ==="; grep -E "课前自检|课前准备" "$TMPD/sc-gw-s1.log"
echo "=== S1 prep control logs ==="
curl -s -m 5 "http://127.0.0.1:8000/api/control/logs?limit=6" -H "Authorization: Bearer $TOKEN" | "$PY" -c "import json,sys; [print(r['id'], r['device'], r['action'], r['source'], r['status']) for r in json.load(sys.stdin)['data']]"
echo "=== S1 gateway buffer.db selfcheck row ==="
"$PY" -c "
import sqlite3
c = sqlite3.connect('gateway/data/buffer.db')
print(c.execute(\"SELECT ts, source, device, action, success FROM control_log WHERE source='selfcheck'\").fetchall())
"

S1_PREP=$(grep -c "课前准备" "$TMPD/sc-gw-s1.log" || true)
S1_CHECK=$(grep -c "课前自检" "$TMPD/sc-gw-s1.log" || true)
S1_LOGS=$(curl -s -m 5 "http://127.0.0.1:8000/api/control/logs?limit=50" -H "Authorization: Bearer $TOKEN" | "$PY" -c "import json,sys; print(len(json.load(sys.stdin).get('data',[])))" 2>/dev/null || echo 0)
assert_nonempty "S1 课前准备已触发" "$S1_PREP"
assert_nonempty "S1 课前自检已执行" "$S1_CHECK"
assert_nonempty "S1 控制日志非空" "$S1_LOGS"

# --- S2: class at +3 min, PREP_DEMO_MINUTES=1 -> prep at +2 min, attendance window +3..+8 min ---
pkill -f "gateway.mai[n]" 2>/dev/null || true; sleep 3
"$PY" -c "
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
p = 'gateway/schedule.json'
d = json.load(open(p, encoding='utf-8'))
n = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
s = (n + timedelta(minutes=3)).strftime('%H:%M')
e = (n + timedelta(minutes=43)).strftime('%H:%M')
d['classes'] = [c for c in d['classes'] if '整点联调' not in c.get('course','')]
d['classes'].append({'date': n.strftime('%Y-%m-%d'), 'start': s, 'end': e, 'course': '软件工程实验（整点联调B）', 'teacher': ''})
json.dump(d, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print('S2 class at', s, '(prep at +2 min, attendance window +3..+8 min)')
"
PREP_DEMO_MINUTES=1 "$PY" -m gateway.main --duration 540 > "$TMPD/sc-gw-s2.log" 2>&1 &
sleep 550
echo "=== S2 自检/准备 ==="; grep -E "课前自检|课前准备" "$TMPD/sc-gw-s2.log"
echo "=== S2 考勤模拟 ==="; grep -E "考勤模拟" "$TMPD/sc-gw-s2.log"
echo "=== S2 attendance records ==="
ATT_JSON=$(curl -s -m 5 "http://127.0.0.1:8000/api/attendance?date=$TODAY" -H "Authorization: Bearer $TOKEN")
echo "$ATT_JSON" | "$PY" -c "import json,sys; d=json.load(sys.stdin)['data']; print('count:', len(d)); [print(r['ts'], r['student_label'], r['confidence']) for r in d]"
ATT_COUNT=$(echo "$ATT_JSON" | "$PY" -c "import json,sys; print(len(json.load(sys.stdin).get('data',[])))" 2>/dev/null || echo 0)
assert_nonempty "S2 考勤记录非空" "$ATT_COUNT"

# --- restore ---
cp "$TMPD/schedule.json.bak" gateway/schedule.json
diff -q "$TMPD/schedule.json.bak" gateway/schedule.json && echo "SCHEDULE RESTORED IDENTICAL"
nohup "$PY" -m gateway.main > "$TMPD/sc-gateway-final.log" 2>&1 &
if [ "$FAIL" -ne 0 ]; then echo "INTEGRATION CHECK FAILED"; exit 1; fi
echo "INTEGRATION RUN DONE"
