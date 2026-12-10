"""MQTT 集成与数据完整性/长稳测试（实验四扩充）。

真实链路：隔离 amqtt broker + 隔离 uvicorn 后端订阅（helpers.IsolatedStack）
+ paho 发布/订阅 + 真实 gateway 组件（Gateway/LocalStore/GatewayMQTT，
临时目录 rules.json/buffer.db、随机端口，绝不碰 gateway/data 与
gateway/rules.json 本体）。

默认运行（不含长稳）：
    cd tests && ~/workspace/.venvs/smart-classroom/bin/python \
        -m unittest test_mqtt_integration -v

长稳 soak 单独运行（60~120 秒，默认 unittest 跳过）：
    cd tests && SMART_CLASSROOM_SOAK_SECONDS=90 \
        ~/workspace/.venvs/smart-classroom/bin/python \
        -m unittest test_mqtt_integration.TestSoak -v
可选 SMART_CLASSROOM_SOAK_RATE（条/秒，默认 20）。

口径说明：
- 传感器用唯一房间号隔离分钟桶（后端通配订阅 classroom/+/sensor/data）；
- 负例断言用“标记消息”同步：同发布端 QoS1 顺序投递，标记入库即证明
  此前消息已被后端处理完，再断言无污染，避免 sleep 猜时序；
- 重复投递无消息 id 可去重（契约未定义），口径为 avg/min/max 不被污染、
  sample_count 按实际投递计数。
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import paho.mqtt.client as mqtt

from helpers import IsolatedStack, free_port
import gateway.main as gw_main
from gateway.local_store import LocalStore
from gateway.main import Gateway

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STACK = None
TOKENS = {}
COLLECTOR = None
_room_seq = [0]

_BROKER_CODE = (
    "import asyncio, sys\n"
    "from amqtt.broker import Broker\n"
    "async def main():\n"
    "    b = Broker({'listeners': {'default': {'type': 'tcp',"
    " 'bind': '127.0.0.1:' + sys.argv[1]}},"
    " 'sys_interval': 10, 'auth': {'allow-anonymous': True}})\n"
    "    await b.start()\n"
    "    await asyncio.Future()\n"
    "asyncio.run(main())\n"
)


def uniq_room():
    _room_seq[0] += 1
    return f"M{_room_seq[0]:03d}"


def uniq_tag(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


class Collector:
    """真实 paho 订阅端：收集 broker 上实际投递的消息。"""

    TOPICS = ("classroom/+/sensor/data", "classroom/101/control/cmd",
              "classroom/101/control/result", "classroom/101/rule/config",
              "classroom/101/alarm")

    def __init__(self, port):
        self.messages = []  # (topic, payload_dict_or_None, raw_bytes)
        self._lock = threading.Lock()
        self._subscribed = threading.Event()
        self._sub_count = 0
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=uniq_tag("collector"))
        self.client.on_message = self._on_message
        self.client.on_subscribe = self._on_subscribe
        self.client.connect("127.0.0.1", port, keepalive=60)
        self.client.loop_start()
        for topic in self.TOPICS:
            self.client.subscribe(topic, qos=1)
        if not self._subscribed.wait(timeout=10):
            raise RuntimeError("collector 订阅超时")

    def _on_subscribe(self, client, userdata, mid, reason_codes, properties=None):
        self._sub_count += 1
        if self._sub_count >= len(self.TOPICS):
            self._subscribed.set()

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except Exception:
            payload = None
        with self._lock:
            self.messages.append((msg.topic, payload, bytes(msg.payload)))

    def find(self, topic, pred=lambda p: True):
        with self._lock:
            return [p for t, p, _ in self.messages
                    if t == topic and isinstance(p, dict) and pred(p)]

    def publish(self, topic, payload, qos=1):
        data = payload if isinstance(payload, (bytes, str)) else json.dumps(
            payload, ensure_ascii=False)
        info = self.client.publish(topic, data, qos=qos)
        info.wait_for_publish(timeout=10)
        assert info.is_published(), f"publish 未确认: {topic}"

    def stop(self):
        self.client.disconnect()
        self.client.loop_stop()


def setUpModule():
    global STACK, COLLECTOR
    STACK = IsolatedStack().__enter__()
    for user in ("admin", "teacher", "student"):
        TOKENS[user] = STACK.login(user, user + "123")
    end = time.time() + 15
    while time.time() < end:
        _, body, _ = STACK.request("GET", "/api/health")
        if body and body["data"].get("broker_connected"):
            break
        time.sleep(0.2)
    else:
        raise RuntimeError("后端未连上隔离 broker")
    COLLECTOR = Collector(STACK.mqtt_port)


def tearDownModule():
    if COLLECTOR is not None:
        COLLECTOR.stop()
    if STACK is not None:
        STACK.__exit__()


def db_rows(sql, params=(), db_path=None):
    conn = sqlite3.connect(db_path or STACK.db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def wait_until(pred, timeout=15, desc="condition"):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = pred()
        if last:
            return last
        time.sleep(0.05)
    raise AssertionError(f"等待超时({timeout}s): {desc}; last={last!r}")


def sensor_payload(room, ts, **over):
    payload = {"room": room, "ts": ts, "temperature": 22.5, "humidity": 45.0,
               "light": 520, "co2": 780, "occupancy": 12, "smoke": False,
               "replayed": False}
    payload.update(over)
    return payload


def publish_sensor(room, ts, **over):
    COLLECTOR.publish(f"classroom/{room}/sensor/data",
                      sensor_payload(room, ts, **over))


def bucket(room, minute):
    rows = db_rows("SELECT * FROM sensor_data WHERE room=? AND minute_ts=?",
                   (room, minute))
    return rows[0] if rows else None


def wait_bucket_count(room, minute, count, timeout=20):
    return wait_until(
        lambda: (lambda r: r if r and r["sample_count"] >= count else None)(
            bucket(room, minute)),
        timeout=timeout, desc=f"bucket {room} {minute} count>={count}")


def marker_processed():
    """发一条唯一房间标记并等其入库，证明此前同发布端消息已处理完。"""
    room = uniq_room()
    publish_sensor(room, "2026-12-02T07:00:00")
    wait_bucket_count(room, "2026-12-02T07:00", 1)
    return room


class gateway_harness:
    """真实 Gateway，隔离临时目录（rules/schedule/buffer）与随机 MQTT 端口。"""

    def __init__(self, rules=None, mqtt_port=None, scenario="normal",
                 interval=5.0):
        self.rules = rules
        self.mqtt_port = mqtt_port or STACK.mqtt_port
        self.scenario = scenario
        self.interval = interval

    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix="smart-classroom-gw-")
        if self.rules is None:
            shutil.copy(os.path.join(REPO, "gateway", "rules.json"),
                        os.path.join(self.tmp, "rules.json"))
        else:
            with open(os.path.join(self.tmp, "rules.json"), "w",
                      encoding="utf-8") as f:
                json.dump({"rules": self.rules}, f, ensure_ascii=False)
        shutil.copy(os.path.join(REPO, "gateway", "schedule.json"),
                    os.path.join(self.tmp, "schedule.json"))
        self._old_base = gw_main.BASE_DIR
        self._old_store = gw_main.LocalStore
        self._old_env = {k: os.environ.get(k)
                         for k in ("MQTT_HOST", "MQTT_PORT")}
        gw_main.BASE_DIR = self.tmp
        buffer_path = os.path.join(self.tmp, "buffer.db")
        gw_main.LocalStore = lambda: LocalStore(buffer_path)
        os.environ["MQTT_HOST"] = "127.0.0.1"
        os.environ["MQTT_PORT"] = str(self.mqtt_port)
        self.gw = Gateway(scenario=self.scenario, interval=self.interval,
                          enable_prep=False, enable_attendance=False)
        return self.gw

    def __exit__(self, *exc):
        try:
            self.gw.shutdown()
        finally:
            gw_main.BASE_DIR = self._old_base
            gw_main.LocalStore = self._old_store
            for k, v in self._old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            shutil.rmtree(self.tmp, ignore_errors=True)
        return False


def start_gateway_mqtt(gw, timeout=10):
    gw.mqtt.start()
    wait_until(lambda: gw.mqtt.is_connected(), timeout=timeout,
               desc="gateway MQTT connected")


def drain_gateway(gw, min_items=1, timeout=10):
    wait_until(lambda: gw.mqtt.inbound.qsize() >= min_items,
               timeout=timeout, desc="gateway inbound queued")
    gw._drain_inbound()


class MqttCase(unittest.TestCase):
    def api(self, method, path, role="admin", body=None):
        status, parsed, _ = STACK.request(method, path,
                                          token=TOKENS[role], body=body)
        return status, parsed

    def assert_bucket(self, room, minute, samples):
        """samples: list of dicts with the 4 numeric metrics (+replayed)."""
        row = wait_bucket_count(room, minute, len(samples))
        self.assertEqual(row["sample_count"], len(samples))
        for key, prefix in (("temperature", "temp"), ("humidity", "hum"),
                            ("light", "light"), ("co2", "co2")):
            values = [float(s[key]) for s in samples]
            with self.subTest(metric=key):
                self.assertAlmostEqual(row[f"{prefix}_avg"],
                                       sum(values) / len(values), places=6)
                self.assertEqual(row[f"{prefix}_min"], min(values))
                self.assertEqual(row[f"{prefix}_max"], max(values))
        self.assertEqual(row["replayed_count"],
                         sum(1 for s in samples if s.get("replayed")))
        return row


class TestSensorAggregation(MqttCase):
    def test_single_sample_avg_min_max_and_api(self):
        room = uniq_room()
        publish_sensor(room, "2026-12-02T08:00:10", temperature=23.5,
                       humidity=41.0, light=610, co2=705)
        row = self.assert_bucket(room, "2026-12-02T08:00", [
            {"temperature": 23.5, "humidity": 41.0, "light": 610, "co2": 705}])
        self.assertEqual(row["replayed_count"], 0)
        status, body = self.api("GET", f"/api/sensor/latest?room={room}")
        self.assertEqual(status, 200)
        data = body["data"]
        self.assertEqual(data["minute_ts"], "2026-12-02T08:00")
        self.assertEqual(data["temperature"],
                         {"avg": 23.5, "min": 23.5, "max": 23.5})
        self.assertEqual(data["sample_count"], 1)
        status, body = self.api(
            "GET", f"/api/sensor/history?room={room}&minutes=60")
        self.assertEqual([r["minute_ts"] for r in body["data"]],
                         ["2026-12-02T08:00"])

    def test_multi_sample_same_minute_aggregation(self):
        room = uniq_room()
        samples = [
            {"temperature": 20.0, "humidity": 40.0, "light": 300, "co2": 600},
            {"temperature": 22.0, "humidity": 50.0, "light": 500, "co2": 800},
            {"temperature": 24.0, "humidity": 45.0, "light": 700, "co2": 1000},
            {"temperature": 21.0, "humidity": 42.5, "light": 400, "co2": 700},
        ]
        for i, s in enumerate(samples):
            publish_sensor(room, f"2026-12-02T08:10:{i * 5:02d}", **s)
        self.assert_bucket(room, "2026-12-02T08:10", samples)

    def test_minute_boundary_buckets(self):
        room = uniq_room()
        publish_sensor(room, "2026-12-02T08:20:59", temperature=20.0)
        publish_sensor(room, "2026-12-02T08:21:00", temperature=26.0)
        publish_sensor(room, "2026-12-02T08:21:59", temperature=28.0)
        base = {"humidity": 45.0, "light": 520, "co2": 780}
        self.assert_bucket(room, "2026-12-02T08:20",
                           [dict(base, temperature=20.0)])
        self.assert_bucket(room, "2026-12-02T08:21",
                           [dict(base, temperature=26.0),
                            dict(base, temperature=28.0)])

    def test_replayed_mix_count_and_note(self):
        room = uniq_room()
        samples = [dict(temperature=20.0 + i, humidity=45.0, light=520,
                        co2=780, replayed=(i >= 2)) for i in range(5)]
        for i, s in enumerate(samples):
            publish_sensor(room, f"2026-12-02T08:30:{i * 5:02d}", **s)
        row = self.assert_bucket(room, "2026-12-02T08:30", samples)
        self.assertEqual(row["replayed_count"], 3)
        self.assertIn("replayed=true", row["note"])

    def test_out_of_order_old_minute_not_latest(self):
        room = uniq_room()
        publish_sensor(room, "2026-12-02T09:05:00", temperature=25.0)
        publish_sensor(room, "2026-12-02T09:03:00", temperature=19.0)
        publish_sensor(room, "2026-12-02T09:04:00", temperature=22.0)
        publish_sensor(room, "2026-12-02T09:03:30", temperature=21.0)
        base = {"humidity": 45.0, "light": 520, "co2": 780}
        self.assert_bucket(room, "2026-12-02T09:03",
                           [dict(base, temperature=19.0),
                            dict(base, temperature=21.0)])
        status, body = self.api("GET", f"/api/sensor/latest?room={room}")
        self.assertEqual(body["data"]["minute_ts"], "2026-12-02T09:05")
        status, body = self.api(
            "GET", f"/api/sensor/history?room={room}&minutes=60")
        self.assertEqual([r["minute_ts"] for r in body["data"]],
                         ["2026-12-02T09:03", "2026-12-02T09:04",
                          "2026-12-02T09:05"])

    def test_duplicate_delivery_does_not_pollute_aggregates(self):
        room = uniq_room()
        payload = sensor_payload(room, "2026-12-02T09:10:00",
                                 temperature=22.0, humidity=44.0,
                                 light=500, co2=700)
        for _ in range(3):
            COLLECTOR.publish(f"classroom/{room}/sensor/data", payload)
        sample = {"temperature": 22.0, "humidity": 44.0, "light": 500,
                  "co2": 700}
        # 无消息 id 不去重：计数按投递 3 次，avg/min/max 不受影响
        self.assert_bucket(room, "2026-12-02T09:10", [sample] * 3)

    def test_interleaved_rooms_isolated(self):
        rooms = [uniq_room() for _ in range(3)]
        expected = {r: [] for r in rooms}
        for i in range(12):
            for j, room in enumerate(rooms):
                s = {"temperature": 18.0 + j * 3 + i * 0.5,
                     "humidity": 35.0 + j * 5 + i,
                     "light": 200 + j * 100 + i * 10,
                     "co2": 500 + j * 100 + i * 7}
                expected[room].append(s)
                publish_sensor(room, f"2026-12-02T09:20:{i * 5:02d}", **s)
        for room in rooms:
            with self.subTest(room=room):
                self.assert_bucket(room, "2026-12-02T09:20", expected[room])

    def test_extreme_valid_values(self):
        room = uniq_room()
        samples = [
            {"temperature": -5.5, "humidity": 0.0, "light": 0, "co2": 0},
            {"temperature": 40.0, "humidity": 100.0, "light": 100000,
             "co2": 5000},
        ]
        for i, s in enumerate(samples):
            publish_sensor(room, f"2026-12-02T09:30:{i * 5:02d}",
                           occupancy=0, **s)
        self.assert_bucket(room, "2026-12-02T09:30", samples)

    def test_occupancy_changes_recorded_once_per_change(self):
        room = uniq_room()
        for i, occ in enumerate([5, 5, 8, 8, 8, 0]):
            publish_sensor(room, f"2026-12-02T09:40:{i * 5:02d}",
                           occupancy=occ)
        wait_bucket_count(room, "2026-12-02T09:40", 6)
        rows = db_rows("SELECT occupancy, source FROM occupancy_record "
                       "WHERE room=? ORDER BY id", (room,))
        self.assertEqual([r["occupancy"] for r in rows], [5, 8, 0])
        self.assertTrue(all(r["source"] == "sensor" for r in rows))

    def test_sensor_devices_synced_including_smoke(self):
        room = uniq_room()
        publish_sensor(room, "2026-12-02T09:50:00", temperature=23.5,
                       humidity=44.0, light=612, co2=765, occupancy=9,
                       smoke=True)
        wait_bucket_count(room, "2026-12-02T09:50", 1)

        def states():
            return {r["code"]: r["state"] for r in db_rows(
                "SELECT code, state FROM device WHERE category='sensor'")}
        wait_until(lambda: states().get("smoke_sensor") == "on",
                   desc="smoke_sensor on")
        st = states()
        self.assertEqual(st["temp_humidity"], "23.5℃/44.0%")
        self.assertEqual(st["light_sensor"], "612lux")
        self.assertEqual(st["co2_sensor"], "765ppm")
        self.assertEqual(st["pir_sensor"], "9人")
        publish_sensor(room, "2026-12-02T09:50:05", smoke=False)
        wait_bucket_count(room, "2026-12-02T09:50", 2)
        wait_until(lambda: states().get("smoke_sensor") == "off",
                   desc="smoke_sensor off")

    def test_large_volume_cross_minute_no_loss(self):
        """1200 条跨 20 个分钟桶：逐桶核对 count/avg/min/max 无丢失。"""
        room = uniq_room()
        start = datetime(2026, 12, 3, 10, 0, 0)
        buckets = {}
        seq = 0
        for b in range(20):
            minute = (start + timedelta(minutes=b)).strftime("%Y-%m-%dT%H:%M")
            buckets[minute] = []
            for i in range(60):
                s = {"temperature": 20.0 + (seq % 17) * 0.25,
                     "humidity": 40.0 + (seq % 13) * 0.5,
                     "light": 300 + (seq % 29) * 10,
                     "co2": 600 + (seq % 31) * 7,
                     "replayed": seq % 10 == 0}
                buckets[minute].append(s)
                ts = (start + timedelta(minutes=b, seconds=i)).isoformat()
                publish_sensor(room, ts, occupancy=seq % 40, **s)
                seq += 1
        self.assertEqual(seq, 1200)
        wait_until(lambda: (db_rows(
            "SELECT COALESCE(SUM(sample_count),0) AS n FROM sensor_data "
            "WHERE room=?", (room,))[0]["n"] >= 1200),
            timeout=60, desc="1200 samples stored")
        total = db_rows("SELECT SUM(sample_count) AS n, "
                        "SUM(replayed_count) AS r FROM sensor_data "
                        "WHERE room=?", (room,))[0]
        self.assertEqual(total["n"], 1200)
        self.assertEqual(total["r"], 120)
        for minute, samples in buckets.items():
            with self.subTest(minute=minute):
                self.assert_bucket(room, minute, samples)


class TestAlarmControlRule(MqttCase):
    def test_alarm_stored_and_queryable(self):
        tag = uniq_tag("alarm")
        COLLECTOR.publish("classroom/101/alarm", {
            "level": "critical", "type": "smoke", "message": tag,
            "value": 1, "ts": "2026-12-02T10:00:00"})
        rows = wait_until(lambda: db_rows(
            "SELECT * FROM alarm_record WHERE message=?", (tag,)),
            desc="alarm stored")
        row = rows[0]
        self.assertEqual((row["room"], row["level"], row["type"],
                          row["value"], row["ack"]),
                         ("101", "critical", "smoke", 1.0, 0))
        status, body = self.api("GET", "/api/alarms?level=critical&unacked=1")
        self.assertEqual(status, 200)
        self.assertIn(tag, [a["message"] for a in body["data"]])

        with self.subTest(case="alarm without value"):
            tag2 = uniq_tag("alarm-novalue")
            COLLECTOR.publish("classroom/101/alarm", {
                "level": "warning", "type": "selfcheck", "message": tag2,
                "ts": "2026-12-02T10:01:00"})
            rows2 = wait_until(lambda: db_rows(
                "SELECT * FROM alarm_record WHERE message=?", (tag2,)),
                desc="alarm without value stored")
            self.assertIsNone(rows2[0]["value"])

    def test_manual_control_full_loop_via_gateway(self):
        """API -> control/cmd -> 真实网关执行 -> control/result -> 日志 done。"""
        with gateway_harness() as gw:
            start_gateway_mqtt(gw)
            for device, action, params in (
                    ("projector", "on", {}),
                    ("ac", "set", {"mode": "cool", "temperature": 24}),
                    ("projector", "off", {})):
                with self.subTest(device=device, action=action):
                    status, body = self.api(
                        "POST", "/api/control", role="teacher",
                        body={"device": device, "action": action,
                              "params": params})
                    self.assertEqual(status, 200, body)
                    self.assertTrue(body["data"]["published"], body)
                    log_id = body["data"]["log_id"]
                    cmds = wait_until(lambda: COLLECTOR.find(
                        "classroom/101/control/cmd",
                        lambda p: p.get("device") == device
                        and p.get("action") == action
                        and p.get("params") == params
                        and p.get("source") == "manual"),
                        desc="control/cmd on broker")
                    self.assertTrue(cmds)
                    drain_gateway(gw)
                    rows = wait_until(lambda: db_rows(
                        "SELECT * FROM control_log WHERE id=? AND "
                        "status='done'", (log_id,)), desc="log done")
                    self.assertIsNotNone(rows[0]["result_ts"])
                    expected_state = "off" if action == "off" else "on"
                    self.assertEqual(gw.devices.get(device)["state"],
                                     expected_state)
                    dev = db_rows("SELECT state FROM device WHERE code=?",
                                  (device,))[0]
                    self.assertEqual(dev["state"], expected_state)
            self.assertEqual(gw.store.control_log_count(), 3)

    def test_control_result_failure_marks_pending_failed(self):
        status, body = self.api("POST", "/api/control", role="teacher",
                                body={"device": "curtain", "action": "on",
                                      "params": {}})
        self.assertEqual(status, 200, body)
        log_id = body["data"]["log_id"]
        COLLECTOR.publish("classroom/101/control/result", {
            "device": "curtain", "action": "on", "success": False,
            "source": "manual", "rule_id": None,
            "ts": "2026-12-02T10:10:00"})
        rows = wait_until(lambda: db_rows(
            "SELECT * FROM control_log WHERE id=? AND status='failed'",
            (log_id,)), desc="log failed")
        self.assertEqual(rows[0]["result_ts"], "2026-12-02T10:10:00")

    def test_rule_result_without_pending_creates_done_log(self):
        pending = {r["device"] for r in db_rows(
            "SELECT DISTINCT device FROM control_log WHERE status='pending'")}
        device = next(d for d in ("fresh_air", "curtain", "projector",
                                  "light", "ac") if d not in pending)
        before = db_rows("SELECT COUNT(*) AS n FROM control_log")[0]["n"]
        COLLECTOR.publish("classroom/101/control/result", {
            "device": device, "action": "on", "success": True,
            "source": "rule", "rule_id": 1, "ts": "2026-12-02T10:11:00"})
        wait_until(lambda: db_rows(
            "SELECT COUNT(*) AS n FROM control_log")[0]["n"] == before + 1,
            desc="rule result log created")
        row = db_rows("SELECT * FROM control_log ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual((row["device"], row["source"], row["rule_id"],
                          row["status"]), (device, "rule", 1, "done"))
        dev = db_rows("SELECT state FROM device WHERE code=?", (device,))[0]
        self.assertEqual(dev["state"], "on")

    def test_rule_config_published_and_gateway_reloads(self):
        """规则增删 -> rule/config 全量下发 -> 网关覆盖 rules.json 并重载。"""
        name = uniq_tag("mqtt-rule")
        rule_id = None
        with gateway_harness() as gw:
            start_gateway_mqtt(gw)
            try:
                status, body = self.api("POST", "/api/rules", body={
                    "name": name, "enabled": True, "level": "warning",
                    "conditions": [{"metric": "co2", "operator": ">",
                                    "value": 1500}],
                    "actions": [{"device": "fresh_air", "action": "on",
                                 "params": {}}]})
                self.assertEqual(status, 200, body)
                rule_id = body["data"]["id"]
                configs = wait_until(lambda: COLLECTOR.find(
                    "classroom/101/rule/config",
                    lambda p: any(r.get("id") == rule_id
                                  for r in p.get("rules", []))),
                    desc="rule/config with new rule")
                full = configs[-1]["rules"]
                self.assertGreaterEqual(len(full), 7)  # 6 种子 + 新规则全量
                drain_gateway(gw)
                self.assertIn(rule_id, [r["id"] for r in gw.rules.rules])
                with open(os.path.join(gw_main.BASE_DIR, "rules.json"),
                          encoding="utf-8") as f:
                    on_disk = json.load(f)["rules"]
                self.assertIn(name, [r["name"] for r in on_disk])
            finally:
                if rule_id is not None:
                    self.api("DELETE", f"/api/rules/{rule_id}")
            wait_until(lambda: COLLECTOR.find(
                "classroom/101/rule/config",
                lambda p: all(r.get("id") != rule_id
                              for r in p.get("rules", []))),
                desc="rule/config after delete")
            drain_gateway(gw)
            self.assertNotIn(rule_id, [r["id"] for r in gw.rules.rules])

    def test_gateway_rule_trigger_result_and_alarm_end_to_end(self):
        rules = [{"id": 1, "name": "CO2超标开新风", "enabled": True,
                  "level": "warning",
                  "conditions": [{"metric": "co2", "operator": ">",
                                  "value": 1000, "hysteresis": 50}],
                  "actions": [{"device": "fresh_air", "action": "on",
                               "params": {}}],
                  "duration_s": None, "grace_ticks": 0}]
        with gateway_harness(rules=rules) as gw:
            start_gateway_mqtt(gw)
            reading = sensor_payload("101", "2026-12-02T10:20:00", co2=1234)
            events = gw.rules.evaluate(
                reading, now=datetime(2026, 12, 2, 10, 20).timestamp())
            self.assertEqual(len(events), 1)
            gw._handle_rule_events(events)
            alarms = wait_until(lambda: db_rows(
                "SELECT * FROM alarm_record WHERE type='co2_high' "
                "AND value=1234"), desc="rule alarm stored")
            self.assertIn("1234", alarms[0]["message"])
            logs = wait_until(lambda: db_rows(
                "SELECT * FROM control_log WHERE source='rule' "
                "AND device='fresh_air' AND status='done' "
                "ORDER BY id DESC LIMIT 1"), desc="rule result stored")
            self.assertEqual(logs[0]["rule_id"], 1)
            self.assertEqual(gw.devices.get("fresh_air")["state"], "on")
            self.assertEqual(gw.store.control_log_count(), 1)
            results = COLLECTOR.find(
                "classroom/101/control/result",
                lambda p: p.get("device") == "fresh_air"
                and p.get("source") == "rule" and p.get("success") is True)
            self.assertTrue(results)

    def test_attendance_focus_occupancy_topics_stored(self):
        label = uniq_tag("演示样本")
        note = uniq_tag("focus")
        with self.subTest(topic="attendance"):
            COLLECTOR.publish("classroom/101/attendance", {
                "student_label": label, "result": "matched",
                "confidence": 0.93, "ts": "2026-12-02T10:30:00"})
            rows = wait_until(lambda: db_rows(
                "SELECT * FROM attendance_record WHERE student_label=?",
                (label,)), desc="attendance stored")
            self.assertEqual((rows[0]["result"], rows[0]["confidence"],
                              rows[0]["source"], rows[0]["date"]),
                             ("matched", 0.93, "mqtt", "2026-12-02"))
        with self.subTest(topic="focus"):
            COLLECTOR.publish("classroom/101/focus", {
                "room": "101", "ts": "2026-12-02T10:31:00",
                "focus_score": 0.92, "basis": "occupancy_stability",
                "changes": 2, "note": note})
            rows = wait_until(lambda: db_rows(
                "SELECT * FROM focus_record WHERE note=?", (note,)),
                desc="focus stored")
            self.assertEqual(rows[0]["focus_score"], 0.92)
        with self.subTest(topic="occupancy"):
            before = db_rows("SELECT COUNT(*) AS n FROM occupancy_record "
                             "WHERE room='101'")[0]["n"]
            last = db_rows("SELECT occupancy FROM occupancy_record "
                           "WHERE room='101' ORDER BY id DESC LIMIT 1")
            new_occ = (last[0]["occupancy"] + 7) % 41 if last else 17
            COLLECTOR.publish("classroom/101/occupancy", {
                "room": "101", "occupancy": new_occ,
                "ts": "2026-12-02T10:32:00"})
            wait_until(lambda: db_rows(
                "SELECT COUNT(*) AS n FROM occupancy_record "
                "WHERE room='101'")[0]["n"] == before + 1,
                desc="occupancy stored")
            row = db_rows("SELECT * FROM occupancy_record WHERE room='101' "
                          "ORDER BY id DESC LIMIT 1")[0]
            self.assertEqual((row["occupancy"], row["source"]),
                             (new_occ, "occupancy"))



class TestRobustness(MqttCase):
    BACKEND_TOPICS = ("classroom/101/sensor/data", "classroom/101/alarm",
                      "classroom/101/control/result",
                      "classroom/101/attendance", "classroom/101/occupancy",
                      "classroom/101/focus")

    def _counts(self):
        return {t: db_rows(f"SELECT COUNT(*) AS n FROM {t}")[0]["n"]
                for t in ("sensor_data", "alarm_record", "control_log",
                          "attendance_record", "occupancy_record",
                          "focus_record")}

    def _stable_counts(self):
        """等计数稳定再取基线：上一用例网关异步回执可能迟到入库。"""
        prev = self._counts()
        for _ in range(25):
            time.sleep(0.2)
            cur = self._counts()
            if cur == prev:
                return cur
            prev = cur
        return prev

    def test_invalid_json_bytes_dropped_thread_survives(self):
        before = self._stable_counts()
        for topic in self.BACKEND_TOPICS:
            with self.subTest(topic=topic):
                COLLECTOR.publish(topic, b"\xff\xfe not json {{{")
        COLLECTOR.publish("classroom/101/alarm", b"")
        marker_processed()
        after = self._counts()
        for table in before:
            expected = before[table] + (1 if table in
                                        ("sensor_data", "occupancy_record")
                                        else 0)
            self.assertEqual(after[table], expected, table)

    def test_non_object_json_dropped_thread_survives(self):
        before = self._stable_counts()
        for topic in self.BACKEND_TOPICS:
            for raw in (b"[1,2,3]", b'"hello"', b"12345", b"null", b"true"):
                with self.subTest(topic=topic, raw=raw):
                    COLLECTOR.publish(topic, raw)
        marker_processed()
        after = self._counts()
        for table in before:
            expected = before[table] + (1 if table in
                                        ("sensor_data", "occupancy_record")
                                        else 0)
            self.assertEqual(after[table], expected, table)

    def test_sensor_missing_fields_rejected(self):
        room = uniq_room()
        publish_sensor(room, "2026-12-02T11:00:00", temperature=22.0)
        wait_bucket_count(room, "2026-12-02T11:00", 1)
        full = sensor_payload(room, "2026-12-02T11:00:05")
        for field in ("temperature", "humidity", "light", "co2",
                      "occupancy", "smoke", "ts"):
            with self.subTest(missing=field):
                payload = {k: v for k, v in full.items() if k != field}
                COLLECTOR.publish(f"classroom/{room}/sensor/data", payload)
        marker_processed()
        row = bucket(room, "2026-12-02T11:00")
        self.assertEqual(row["sample_count"], 1)
        self.assertEqual(row["temp_avg"], 22.0)

    def test_sensor_wrong_types_rejected_no_pollution(self):
        room = uniq_room()
        publish_sensor(room, "2026-12-02T11:10:00", temperature=22.0,
                       co2=700)
        wait_bucket_count(room, "2026-12-02T11:10", 1)
        bad_values = [
            ("temperature", "hot"), ("temperature", "22.5"),
            ("temperature", True), ("temperature", None),
            ("temperature", [22.5]), ("humidity", {"v": 45}),
            ("light", "bright"), ("co2", False),
            ("occupancy", "many"), ("occupancy", 12.5),
            ("occupancy", True), ("occupancy", -1),
            ("smoke", "yes"), ("smoke", 1), ("replayed", "true"),
        ]
        for field, value in bad_values:
            with self.subTest(field=field, value=repr(value)):
                publish_sensor(room, "2026-12-02T11:10:05",
                               **{field: value})
        # NaN/Infinity 不是合法 JSON 数值，Python json 却能解析，必须拒绝
        for field, literal in (("temperature", "NaN"), ("co2", "Infinity"),
                               ("humidity", "-Infinity")):
            with self.subTest(field=field, literal=literal):
                payload = sensor_payload(room, "2026-12-02T11:10:05",
                                         temperature=99.0)
                raw = json.dumps(payload).replace(
                    f'"{field}": {json.dumps(payload[field])}',
                    f'"{field}": {literal}')
                assert literal in raw
                COLLECTOR.publish(f"classroom/{room}/sensor/data",
                                  raw.encode())
        marker_processed()
        row = bucket(room, "2026-12-02T11:10")
        self.assertEqual(row["sample_count"], 1)
        self.assertEqual((row["temp_avg"], row["co2_avg"]), (22.0, 700.0))

    def test_sensor_bad_ts_rejected_not_bucketed_into_now(self):
        room = uniq_room()
        now_minute_rows = db_rows(
            "SELECT COUNT(*) AS n FROM sensor_data WHERE room=?", (room,))
        self.assertEqual(now_minute_rows[0]["n"], 0)
        for bad_ts in (12345, ["2026-12-02"], {"t": 1}, None, "",
                       "not-a-time", "2026-13-02T11:20:00",
                       "2026-12-02T99:20:00", "2026-12-02"):
            with self.subTest(ts=repr(bad_ts)):
                payload = sensor_payload(room, "2026-12-02T11:20:00")
                payload["ts"] = bad_ts
                COLLECTOR.publish(f"classroom/{room}/sensor/data", payload)
        marker_processed()
        self.assertEqual(db_rows(
            "SELECT COUNT(*) AS n FROM sensor_data WHERE room=?",
            (room,))[0]["n"], 0)
        publish_sensor(room, "2026-12-02T11:20:00")
        wait_bucket_count(room, "2026-12-02T11:20", 1)

    def test_other_topics_invalid_fields_rejected(self):
        tag = uniq_tag("bad")
        before = self._stable_counts()
        cases = [
            ("classroom/101/alarm", {"level": "fatal", "type": "smoke",
                                     "message": tag, "value": 1,
                                     "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/alarm", {"level": "warning", "type": "",
                                     "message": tag,
                                     "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/alarm", {"level": "warning", "type": "smoke",
                                     "message": {"x": tag},
                                     "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/alarm", {"level": "warning", "type": "smoke",
                                     "message": tag, "value": "high",
                                     "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/alarm", {"level": "warning", "type": "smoke",
                                     "message": tag, "ts": 12345}),
            ("classroom/101/control/result",
             {"device": "light", "action": "explode", "success": True,
              "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/control/result",
             {"device": "light", "action": "on", "success": "false",
              "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/control/result",
             {"action": "on", "success": True,
              "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/control/result",
             {"device": "light", "action": "on", "success": True,
              "rule_id": "one", "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/attendance",
             {"student_label": "", "result": "matched", "confidence": 0.9,
              "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/attendance",
             {"student_label": tag, "result": "bogus", "confidence": 0.9,
              "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/attendance",
             {"student_label": tag, "result": "matched", "confidence": 9.9,
              "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/focus",
             {"room": "101", "focus_score": "high", "note": tag,
              "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/focus",
             {"room": "101", "focus_score": 1.5, "note": tag,
              "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/occupancy",
             {"room": "101", "occupancy": "many",
              "ts": "2026-12-02T11:30:00"}),
            ("classroom/101/occupancy",
             {"room": "101", "occupancy": -3, "ts": "2026-12-02T11:30:00"}),
        ]
        for topic, payload in cases:
            with self.subTest(topic=topic, payload=str(payload)[:60]):
                COLLECTOR.publish(topic, payload)
        marker_processed()
        after = self._counts()
        for table in before:
            expected = before[table] + (1 if table in
                                        ("sensor_data", "occupancy_record")
                                        else 0)
            self.assertEqual(after[table], expected, table)
        self.assertEqual(db_rows(
            "SELECT COUNT(*) AS n FROM alarm_record WHERE message LIKE ?",
            (f"%{tag}%",))[0]["n"], 0)

    def test_topic_payload_room_mismatch_rejected(self):
        topic_room, payload_room = uniq_room(), uniq_room()
        COLLECTOR.publish(f"classroom/{topic_room}/sensor/data",
                          sensor_payload(payload_room, "2026-12-02T11:40:00"))
        tag = uniq_tag("spoof-room")
        COLLECTOR.publish("classroom/101/alarm", {
            "room": payload_room, "level": "info", "type": "empty",
            "message": tag, "ts": "2026-12-02T11:41:00"})
        marker_processed()
        self.assertIsNone(bucket(topic_room, "2026-12-02T11:40"))
        self.assertIsNone(bucket(payload_room, "2026-12-02T11:40"))
        self.assertEqual(db_rows(
            "SELECT COUNT(*) AS n FROM alarm_record WHERE message=?",
            (tag,))[0]["n"], 0)

    def test_unknown_topic_and_extra_fields_ignored(self):
        room = uniq_room()
        COLLECTOR.publish("classroom/101/unknown/topic",
                          {"hello": "world"})
        COLLECTOR.publish("classroom/101/sensor/data/extra",
                          sensor_payload("101", "2026-12-02T11:50:00"))
        payload = sensor_payload(room, "2026-12-02T11:50:00",
                                 temperature=21.0)
        payload["extra_field"] = {"nested": [1, 2, 3]}
        payload["firmware"] = "x" * 5000
        COLLECTOR.publish(f"classroom/{room}/sensor/data", payload)
        row = wait_bucket_count(room, "2026-12-02T11:50", 1)
        self.assertEqual(row["temp_avg"], 21.0)
        marker_processed()  # 后端仍存活

    def test_gateway_inbound_garbage_does_not_crash_or_corrupt_rules(self):
        with gateway_harness() as gw:
            start_gateway_mqtt(gw)
            rules_path = os.path.join(gw_main.BASE_DIR, "rules.json")
            with open(rules_path, encoding="utf-8") as f:
                rules_before = f.read()
            garbage = [
                ("classroom/101/control/cmd", b"not json {{{"),
                ("classroom/101/control/cmd", b"[1,2,3]"),
                ("classroom/101/control/cmd", {"action": "on"}),
                ("classroom/101/control/cmd",
                 {"device": "nope", "action": "on", "params": {}}),
                ("classroom/101/control/cmd",
                 {"device": "light", "action": "explode", "params": {}}),
                ("classroom/101/control/cmd",
                 {"device": "ac", "action": "set", "params": ["cool"]}),
                ("classroom/101/rule/config", {"rules": "junk"}),
                ("classroom/101/rule/config", {"rules": [123, "x"]}),
                ("classroom/101/rule/config",
                 {"rules": [{"id": "x", "conditions": [], "actions": []}]}),
                ("classroom/101/rule/config", b'"just a string"'),
            ]
            for topic, payload in garbage:
                with self.subTest(topic=topic, payload=str(payload)[:50]):
                    COLLECTOR.publish(topic, payload)
                    # 非 JSON/非对象在网关 MQTT 层丢弃，不进队列；其余进队列
                    time.sleep(0.15)
                    gw._drain_inbound()
            with open(rules_path, encoding="utf-8") as f:
                self.assertEqual(f.read(), rules_before)
            self.assertEqual(len(gw.rules.rules), 6)
            self.assertEqual(gw.devices.get("light")["state"], "off")
            # 垃圾之后有效命令仍能执行
            COLLECTOR.publish("classroom/101/control/cmd", {
                "device": "light", "action": "on",
                "params": {"brightness": 80}, "source": "manual",
                "rule_id": None, "ts": "2026-12-02T12:00:00"})
            drain_gateway(gw)
            self.assertEqual(gw.devices.get("light")["state"], "on")
            self.assertEqual(gw.devices.get("light")["brightness"], 80)


class TestOfflineReplay(MqttCase):
    def test_buffer_then_replay_sensor_in_order(self):
        room = "101"  # 网关固定发 classroom/101/sensor/data，靠唯一分钟桶隔离
        with gateway_harness() as gw:
            # 未连接：publish 必须报 False（主循环据此走本地缓冲）
            self.assertFalse(gw.mqtt.publish(
                "classroom/101/sensor/data",
                sensor_payload(room, "2026-12-02T13:00:00")))
            samples = []
            for i in range(10):
                s = {"temperature": 20.0 + i * 0.5, "humidity": 45.0,
                     "light": 500, "co2": 1700 + i, "replayed": True}
                samples.append(s)
                gw.store.buffer_reading(sensor_payload(
                    room, f"2026-12-02T13:00:{i * 5:02d}",
                    **{k: v for k, v in s.items() if k != "replayed"}))
            self.assertEqual(gw.store.pending_count(), 10)
            start_gateway_mqtt(gw)
            gw._replay_buffer()
            self.assertEqual(gw.store.pending_count(), 0)
            row = self.assert_bucket(room, "2026-12-02T13:00", samples)
            self.assertEqual(row["replayed_count"], 10)
            delivered = COLLECTOR.find(
                "classroom/101/sensor/data",
                lambda p: p.get("replayed") is True
                and 1700 <= p.get("co2", 0) < 1710)
            self.assertEqual([p["co2"] for p in delivered],
                             [1700 + i for i in range(10)])

    def test_buffer_then_replay_alarms(self):
        tag = uniq_tag("replay-alarm")
        with gateway_harness() as gw:
            for i in range(3):
                gw.store.buffer_alarm({
                    "level": "warning", "type": "co2_high",
                    "message": f"{tag}-{i}", "value": 1100 + i,
                    "ts": f"2026-12-02T13:10:0{i}"})
            self.assertEqual(gw.store.pending_alarm_count(), 3)
            start_gateway_mqtt(gw)
            gw._replay_alarms()
            self.assertEqual(gw.store.pending_alarm_count(), 0)
            rows = wait_until(lambda: db_rows(
                "SELECT * FROM alarm_record WHERE message LIKE ? "
                "ORDER BY id", (tag + "%",)) or None,
                desc="replayed alarms stored")
            wait_until(lambda: len(db_rows(
                "SELECT * FROM alarm_record WHERE message LIKE ?",
                (tag + "%",))) == 3, desc="all 3 replayed alarms")
            delivered = COLLECTOR.find(
                "classroom/101/alarm",
                lambda p: str(p.get("message", "")).startswith(tag))
            self.assertEqual([p["message"] for p in delivered],
                             [f"{tag}-{i}" for i in range(3)])
            self.assertTrue(all(p.get("replayed") is True
                                for p in delivered))

    def test_replay_more_than_one_batch_600(self):
        """缓冲 600 条（>单批 500）一次补传必须全部送达，不留尾巴。"""
        room = "101"  # 靠 13:20 起的唯一分钟桶隔离
        with gateway_harness() as gw:
            start = datetime(2026, 12, 2, 13, 20, 0)
            for i in range(600):
                ts = (start + timedelta(seconds=i)).isoformat()
                gw.store.buffer_reading(sensor_payload(
                    room, ts, temperature=21.0, co2=700))
            self.assertEqual(gw.store.pending_count(), 600)
            start_gateway_mqtt(gw)
            gw._replay_buffer()
            self.assertEqual(gw.store.pending_count(), 0)
            scope = ("WHERE room=? AND minute_ts>='2026-12-02T13:20' "
                     "AND minute_ts<'2026-12-02T13:30'")
            wait_until(lambda: db_rows(
                "SELECT COALESCE(SUM(sample_count),0) AS n "
                f"FROM sensor_data {scope}", (room,))[0]["n"] >= 600,
                timeout=30, desc="600 replayed stored")
            total = db_rows(
                "SELECT SUM(sample_count) AS n, SUM(replayed_count) AS r "
                f"FROM sensor_data {scope}", (room,))[0]
            self.assertEqual((total["n"], total["r"]), (600, 600))

    def test_replay_interrupted_keeps_remainder_no_duplicates(self):
        room = "101"
        with gateway_harness() as gw:
            for i in range(10):
                gw.store.buffer_reading(sensor_payload(
                    room, f"2026-12-02T13:40:{i * 5:02d}", co2=1800 + i))
            start_gateway_mqtt(gw)
            real_publish = gw.mqtt.publish
            calls = [0]

            def flaky(topic, payload, **kw):
                calls[0] += 1
                if calls[0] > 4:
                    return False  # 模拟补传中途再次断线
                return real_publish(topic, payload, **kw)
            gw.mqtt.publish = flaky
            gw._replay_buffer()
            self.assertEqual(gw.store.pending_count(), 6)
            gw.mqtt.publish = real_publish
            gw._replay_buffer()
            self.assertEqual(gw.store.pending_count(), 0)
            row = wait_bucket_count(room, "2026-12-02T13:40", 10)
            self.assertEqual(row["sample_count"], 10)
            self.assertEqual(row["replayed_count"], 10)
            self.assertEqual(row["co2_min"], 1800.0)
            self.assertEqual(row["co2_max"], 1809.0)

    def test_gateway_broker_kill_restart_reconnect_and_replay(self):
        """真实断网：杀 broker -> 网关感知断线并缓冲 -> broker 重启 ->
        网关自动重连 -> 补传按序送达订阅端。"""
        port = free_port()
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")

        def spawn_broker():
            return subprocess.Popen(
                [sys.executable, "-c", _BROKER_CODE, str(port)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=env)
        broker = spawn_broker()
        room = "101"
        try:
            with gateway_harness(mqtt_port=port) as gw:
                start_gateway_mqtt(gw)
                broker.terminate()
                broker.wait(timeout=5)
                wait_until(lambda: not gw.mqtt.is_connected(), timeout=15,
                           desc="gateway notices disconnect")
                for i in range(5):
                    payload = sensor_payload(
                        room, f"2026-12-02T14:00:{i * 5:02d}", co2=1900 + i)
                    self.assertFalse(gw.mqtt.publish(
                        f"classroom/{room}/sensor/data", payload))
                    gw.store.buffer_reading(payload)
                self.assertEqual(gw.store.pending_count(), 5)
                broker = spawn_broker()
                wait_until(lambda: gw.mqtt.is_connected(), timeout=30,
                           desc="gateway auto-reconnects")
                collector = Collector(port)
                try:
                    gw._replay_buffer()
                    self.assertEqual(gw.store.pending_count(), 0)
                    wait_until(lambda: len(collector.find(
                        "classroom/101/sensor/data")) >= 5,
                        desc="all 5 replayed")
                    delivered = collector.find("classroom/101/sensor/data")
                    self.assertEqual([p["co2"] for p in delivered],
                                     [1900 + i for i in range(5)])
                    self.assertTrue(all(p.get("replayed") is True
                                        for p in delivered))
                finally:
                    collector.stop()
        finally:
            if broker.poll() is None:
                broker.terminate()
                broker.wait(timeout=5)

    def test_backend_broker_restart_resubscribes(self):
        """后端侧：杀 broker -> health 断开 -> 重启 -> 自动重连重订阅，
        之后传感器消息仍入库。"""
        status, body, _ = STACK.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["data"]["broker_connected"])
        self.assertEqual(body["data"]["db"], "ok")
        stack = IsolatedStack().__enter__()
        broker2 = None
        try:
            stack.login("admin", "admin123")
            pub = Collector(stack.mqtt_port)
            try:
                room1 = uniq_room()
                pub.publish(f"classroom/{room1}/sensor/data",
                            sensor_payload(room1, "2026-12-02T14:10:00"))
                wait_until(lambda: db_rows(
                    "SELECT * FROM sensor_data WHERE room=?", (room1,),
                    db_path=stack.db_path), desc="before restart stored")
                stack._procs[0].terminate()  # 隔离 broker
                stack._procs[0].wait(timeout=5)

                def disconnected():
                    _, body, _ = stack.request("GET", "/api/health")
                    return body and not body["data"]["broker_connected"]
                wait_until(disconnected, timeout=20,
                           desc="health shows disconnected")
                broker2 = subprocess.Popen(
                    [sys.executable, "-c", _BROKER_CODE,
                     str(stack.mqtt_port)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
                wait_until(lambda: (lambda b: b and
                                    b["data"]["broker_connected"])(
                    stack.request("GET", "/api/health")[1]),
                    timeout=30, desc="backend reconnects")
                room2 = uniq_room()
                pub2 = Collector(stack.mqtt_port)
                try:
                    pub2.publish(f"classroom/{room2}/sensor/data",
                                 sensor_payload(room2,
                                                "2026-12-02T14:11:00"))
                    wait_until(lambda: db_rows(
                        "SELECT * FROM sensor_data WHERE room=?", (room2,),
                        db_path=stack.db_path),
                        desc="after restart stored (resubscribed)")
                finally:
                    pub2.stop()
            finally:
                pub.stop()
        finally:
            if broker2 is not None and broker2.poll() is None:
                broker2.terminate()
                broker2.wait(timeout=5)
            stack.__exit__()

    def test_real_gateway_run_loop_publishes_and_triggers_rule(self):
        """真实 Gateway.run 主循环（light-low 场景，0.2s 周期约 1.4s）：
        传感器数据入库且光照规则触发 control/result。"""
        before = db_rows("SELECT COALESCE(SUM(sample_count),0) AS n "
                         "FROM sensor_data WHERE room='101'")[0]["n"]
        before_logs = db_rows(
            "SELECT COUNT(*) AS n FROM control_log WHERE source='rule' "
            "AND device='light'")[0]["n"]
        with gateway_harness(scenario="light-low", interval=0.2) as gw:
            gw.run(duration_s=1.4)
        after = wait_until(lambda: (lambda n: n if n >= before + 3 else None)(
            db_rows("SELECT COALESCE(SUM(sample_count),0) AS n "
                    "FROM sensor_data WHERE room='101'")[0]["n"]),
            timeout=15, desc="gateway readings stored")
        self.assertGreaterEqual(after - before, 3)
        wait_until(lambda: db_rows(
            "SELECT COUNT(*) AS n FROM control_log WHERE source='rule' "
            "AND device='light'")[0]["n"] > before_logs,
            timeout=15, desc="light rule result stored")


SOAK_SECONDS = float(os.environ.get("SMART_CLASSROOM_SOAK_SECONDS", "0") or 0)


@unittest.skipUnless(SOAK_SECONDS > 0,
                     "长稳 soak 默认跳过；设 SMART_CLASSROOM_SOAK_SECONDS=90 "
                     "单独运行（见文件头命令）")
class TestSoak(MqttCase):
    def test_soak_sustained_publish_no_loss(self):
        rate = float(os.environ.get("SMART_CLASSROOM_SOAK_RATE", "20"))
        room = uniq_room()
        tag = uniq_tag("soak-alarm")
        sent = 0
        alarms_sent = 0
        start = time.monotonic()
        deadline = start + SOAK_SECONDS
        next_tick = start
        while time.monotonic() < deadline:
            now = datetime.now()
            publish_sensor(
                room, now.strftime("%Y-%m-%dT%H:%M:%S"),
                temperature=22.0 + (sent % 10) * 0.1,
                co2=700 + (sent % 50), occupancy=sent % 40)
            sent += 1
            if sent % 100 == 0:
                COLLECTOR.publish("classroom/101/alarm", {
                    "level": "info", "type": "empty",
                    "message": f"{tag}-{alarms_sent}",
                    "ts": now.strftime("%Y-%m-%dT%H:%M:%S")})
                alarms_sent += 1
            next_tick += 1.0 / rate
            time.sleep(max(0.0, next_tick - time.monotonic()))
        elapsed = time.monotonic() - start
        wait_until(lambda: db_rows(
            "SELECT COALESCE(SUM(sample_count),0) AS n FROM sensor_data "
            "WHERE room=?", (room,))[0]["n"] >= sent,
            timeout=30, desc="soak all samples stored")
        total = db_rows("SELECT SUM(sample_count) AS n FROM sensor_data "
                        "WHERE room=?", (room,))[0]["n"]
        alarm_total = db_rows(
            "SELECT COUNT(*) AS n FROM alarm_record WHERE message LIKE ?",
            (tag + "%",))[0]["n"]
        print(f"\n[soak] duration={elapsed:.1f}s rate={rate}/s sent={sent} "
              f"stored={total} alarms_sent={alarms_sent} "
              f"alarms_stored={alarm_total}")
        self.assertGreaterEqual(elapsed, SOAK_SECONDS * 0.95)
        self.assertEqual(total, sent)
        self.assertEqual(alarm_total, alarms_sent)


if __name__ == "__main__":
    unittest.main(verbosity=2)
