"""冒烟测试（只用 urllib 标准库 + paho-mqtt 做 MQTT 收发；paho 已在 venv 内）。

前置：broker 已启动（python scripts/run_broker.py），后端已启动
（cd platform && uvicorn app.main:app --host 127.0.0.1 --port 8000）。
用法：~/workspace/.venvs/smart-classroom/bin/python smoke_test.py
全部 6 项通过返回 exit 0，否则 exit 1；每步打印 PASS/FAIL 与关键输出原文。
"""
import json
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

import paho.mqtt.client as mqtt

BASE = "http://127.0.0.1:8000"
DB = "data/smart_classroom.db"
MQTT_HOST, MQTT_PORT = "127.0.0.1", 18883

passed, failed = [], []


def check(name, cond, detail=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")
    (passed if cond else failed).append(name)


def req(method, path, token=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


# ---- MQTT 小工具 ----
class Collector:
    def __init__(self, topics):
        self.msgs = []
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_message = lambda c, u, m: self.msgs.append(
            (m.topic, json.loads(m.payload.decode())))
        self.client.connect(MQTT_HOST, MQTT_PORT, 60)
        for t in topics:
            self.client.subscribe(t, qos=1)
        self.client.loop_start()

    def wait_for(self, pred, timeout=6.0):
        end = time.time() + timeout
        while time.time() < end:
            for topic, payload in self.msgs:
                if pred(topic, payload):
                    return payload
            time.sleep(0.2)
        return None

    def stop(self):
        self.client.loop_stop()
        self.client.disconnect()


def mqtt_pub(topic, payload):
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    c.connect(MQTT_HOST, MQTT_PORT, 60)
    c.loop_start()
    info = c.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1)
    info.wait_for_publish(timeout=5)
    time.sleep(0.3)
    c.loop_stop()
    c.disconnect()


def now_iso():
    """当前北京时间（与 app/beijing_time.py 同一口径；测试模拟网关发数）。"""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Asia/Shanghai")
    except Exception:  # Windows 无 tzdata：回落固定 +8
        from datetime import timedelta, timezone
        tz = timezone(timedelta(hours=8))
    return datetime.now(tz).replace(tzinfo=None).isoformat(timespec="seconds")


def main():
    # 1. health
    st, health = req("GET", "/api/health")
    check("1 health 返回 ok",
          st == 200 and health.get("code") == 0 and health["data"]["db"] == "ok",
          f"status={st} body={health}")

    # 2. 登录三个账号；无 token 拒绝
    tokens = {}
    for user, pw in [("admin", "admin123"), ("teacher", "teacher123"),
                     ("student", "student123")]:
        st, body = req("POST", "/api/auth/login", body={"username": user, "password": pw})
        ok = st == 200 and body.get("code") == 0 and body["data"]["token"].startswith("demo-")
        check(f"2 登录 {user}", ok, f"body={body}")
        if ok:
            tokens[user] = body["data"]["token"]
    st, _ = req("GET", "/api/devices")
    check("2 无 token 访问 /api/devices 被拒绝", st == 401, f"status={st}")
    admin = tokens.get("admin", "")

    # 3. MQTT 发 3 条 sensor/data（隔离房间 102，同分钟桶，第 3 条 replayed=true；
    #    不用 101 是因为网关每 5 秒也在往 101 的当前分钟桶写数，样本数会被污染）
    ts = now_iso()
    for i, (temp, co2, replayed) in enumerate([(22.5, 780, False), (23.0, 820, False),
                                               (23.5, 900, True)]):
        mqtt_pub("classroom/102/sensor/data", {
            "room": "102", "ts": ts, "temperature": temp, "humidity": 45.0 + i,
            "light": 520, "co2": co2, "occupancy": 12, "smoke": False,
            "replayed": replayed})
    time.sleep(1.0)
    st, latest = req("GET", "/api/sensor/latest?room=102", token=admin)
    d = latest.get("data") or {}
    check("3 /api/sensor/latest 能看到数据",
          st == 200 and d.get("sample_count") == 3 and d["co2"]["avg"] == (780 + 820 + 900) / 3,
          f"body={latest}")
    st, hist = req("GET", "/api/sensor/history?room=102&minutes=60", token=admin)
    check("3 /api/sensor/history 返回聚合序列",
          st == 200 and len(hist.get("data") or []) >= 1, f"n={len(hist.get('data') or [])}")
    con = sqlite3.connect(DB)
    rows = con.execute(
        "SELECT room, minute_ts, temp_avg, temp_min, temp_max, co2_avg, sample_count,"
        " replayed_count, note FROM sensor_data WHERE room='102'"
        " ORDER BY id DESC LIMIT 3").fetchall()
    con.close()
    print("    sqlite3 sensor_data:", rows)
    check("3 数据库 sensor_data 有分钟聚合行",
          rows and rows[0][6] == 3 and rows[0][7] == 1, f"rows={rows}")
    st, occ = req("GET", "/api/occupancy/latest?room=102", token=admin)
    check("3 /api/occupancy/latest 人数 12（102 房）",
          st == 200 and (occ.get("data") or {}).get("occupancy") == 12, f"body={occ}")

    # 4. 规则 CRUD + rule/config 全量同步
    collector = Collector(["classroom/101/rule/config"])
    time.sleep(0.5)
    st, created = req("POST", "/api/rules", token=admin, body={
        "name": "冒烟测试规则", "enabled": True, "level": "warning",
        "conditions": [{"metric": "co2", "operator": ">", "value": 2000}],
        "actions": [{"device": "fresh_air", "action": "on", "params": {}}]})
    rid = (created.get("data") or {}).get("id")
    check("4 新增测试规则", st == 200 and rid is not None, f"body={created}")
    got = collector.wait_for(
        lambda t, p: any(r.get("name") == "冒烟测试规则" for r in p.get("rules", [])))
    check("4 rule/config 收到含新规则的全量规则", got is not None,
          f"rules_n={len(got['rules']) if got else 0}")
    st, _ = req("DELETE", f"/api/rules/{rid}", token=admin)
    got2 = collector.wait_for(
        lambda t, p: all(r.get("name") != "冒烟测试规则" for r in p.get("rules", []))
        and any(r.get("name") == "CO2超标开新风" for r in p.get("rules", [])), timeout=6.0)
    check("4 删除后 rule/config 全量规则不再含测试规则", got2 is not None)
    collector.stop()

    # 5. 手动控制 + control/result 回执
    collector = Collector(["classroom/101/control/cmd"])
    time.sleep(0.5)
    st, ctrl = req("POST", "/api/control", token=admin,
                   body={"device": "light", "action": "on", "params": {"brightness": 100}})
    log_id = (ctrl.get("data") or {}).get("log_id")
    check("5 POST /api/control 返回 log id", st == 200 and log_id is not None, f"body={ctrl}")
    cmd = collector.wait_for(
        lambda t, p: p.get("device") == "light" and p.get("action") == "on"
        and p.get("source") == "manual")
    check("5 control/cmd 收到手动命令", cmd is not None, f"cmd={cmd}")
    collector.stop()
    mqtt_pub("classroom/101/control/result", {
        "device": "light", "action": "on", "success": True,
        "source": "manual", "rule_id": None, "ts": now_iso()})
    time.sleep(1.0)
    st, logs = req("GET", "/api/control/logs", token=admin)
    match = [x for x in (logs.get("data") or []) if x["id"] == log_id]
    check("5 control/result 后 control_log 状态变 done",
          bool(match) and match[0]["status"] == "done", f"log={match}")

    # 6. 告警 + ack
    mqtt_pub("classroom/101/alarm", {
        "room": "101", "level": "warning", "type": "co2_high",
        "message": "CO2 浓度 1120ppm 超过 1000ppm 阈值", "value": 1120, "ts": now_iso()})
    time.sleep(1.0)
    st, alarms = req("GET", "/api/alarms?unacked=1", token=admin)
    hit = [a for a in (alarms.get("data") or []) if a.get("type") == "co2_high"
           and a.get("value") == 1120]
    check("6 /api/alarms 查到新告警", bool(hit), f"alarms={alarms.get('data')}")
    aid = hit[0]["id"] if hit else None
    if aid:
        st, acked = req("PATCH", f"/api/alarms/{aid}/ack", token=admin)
        check("6 ack 告警成功", st == 200 and (acked.get("data") or {}).get("ack") is True,
              f"body={acked}")
        st, alarms2 = req("GET", "/api/alarms?unacked=1", token=admin)
        gone = all(a["id"] != aid for a in (alarms2.get("data") or []))
        check("6 ack 后 unacked 不再含它", gone)
    else:
        check("6 ack 告警成功", False, "未找到告警，无法 ack")
        check("6 ack 后 unacked 不再含它", False, "未找到告警")

    print(f"\n== 汇总：通过 {len(passed)} 项，失败 {len(failed)} 项 ==")
    if failed:
        print("失败项：", failed)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
