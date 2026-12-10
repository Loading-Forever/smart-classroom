"""API 全端点矩阵与安全/健壮性测试（实验四扩充，补充 tests/test_api.py）。

覆盖口径：
- 每个路由的正常/边界/非法/权限组合；并发写、重复请求与幂等语义如实断言；
- 安全健壮性：超长、Unicode、SQL 注入字符串、伪造/篡改 token、错误
  Content-Type、超大 limit、负数/零/极值、坏 JSON/数组/标量 body、NaN/Infinity。
- 需要传感器/专注度/人数/告警/考勤历史数据时：这些数据在真实系统里经 MQTT
  入库，本套件无 MQTT 造数通道，故与 test_api.py 一致，直接向隔离栈的临时
  SQLite（STACK.db_path）插入带唯一 room/level/label 标记的行，再经 HTTP 断言；
  能走 API 造数的（设备/规则/控制/补签）一律走 API。
- 设计限制如实断言并在注释中标明（不改测试迎合错误）：原型 token 无签名/无过期、
  无幂等键、focus history 的 minutes 只校验不按时间窗过滤、422/404/405 不走信封等。
本文件独立起隔离栈，可单独运行，也可与 test_api.py 同进程先后运行。
"""
import json
import os
import sqlite3
import sys
import time
import unittest
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import IsolatedStack

STACK = None
TOKENS = {}
SUBTESTS = 0
INT64_MAX = 9223372036854775807
INT32_MAX = 2147483647


def setUpModule():
    global STACK
    STACK = IsolatedStack().__enter__()
    for user in ("admin", "teacher", "student"):
        TOKENS[user] = STACK.login(user, user + "123")
    end = time.time() + 10
    while time.time() < end:
        _, body, _ = STACK.request("GET", "/api/health")
        if body and body["data"].get("broker_connected"):
            break
        time.sleep(0.2)


def tearDownModule():
    print(f"\n[test_api_matrix] subTest 场景数: {SUBTESTS}")
    if STACK is not None:
        STACK.__exit__()


def req(method, path, role=None, body=None, **kw):
    token = TOKENS.get(role) if role else kw.pop("token", None)
    return STACK.request(method, path, token=token, body=body, **kw)


def uniq(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def db_insert(sql, params=()):
    """向隔离临时库造数（仅限无 API/MQTT 造数通道的历史类数据，见模块 docstring）。"""
    con = sqlite3.connect(STACK.db_path)
    try:
        cur = con.execute(sql, params)
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


class MatrixCase(unittest.TestCase):
    def subTest(self, *args, **kwargs):
        global SUBTESTS
        SUBTESTS += 1
        return super().subTest(*args, **kwargs)

    def assertEnvelopeOk(self, status, body):
        self.assertEqual(status, 200, body)
        self.assertEqual(body.get("code"), 0, body)
        self.assertEqual(set(body), {"code", "msg", "data"})
        return body["data"]

    def assertStatus(self, expected, method, path, role="admin", body=None, **kw):
        status, resp, _ = req(method, path, role=role, body=body, **kw)
        self.assertEqual(status, expected, (method, path, resp))
        return resp

    def make_device(self, **over):
        payload = {"code": uniq("dev"), "name": "矩阵设备", "kind": "light"}
        payload.update(over)
        status, body, _ = req("POST", "/api/devices", role="admin", body=payload)
        return self.assertEnvelopeOk(status, body)

    def make_rule(self, **over):
        payload = {"name": uniq("rule"),
                   "conditions": [{"metric": "co2", "operator": ">", "value": 1000}],
                   "actions": [{"device": "fresh_air", "action": "on", "params": {}}]}
        payload.update(over)
        status, body, _ = req("POST", "/api/rules", role="admin", body=payload)
        return self.assertEnvelopeOk(status, body)

    def insert_alarm(self, level, ack=0):
        return db_insert(
            "INSERT INTO alarm_record (room, level, type, message, value, ts, ack)"
            " VALUES ('101', ?, 'mx', '矩阵告警', 1, '2026-12-10T10:00:00', ?)",
            (level, ack))


class TestAuthMatrix(MatrixCase):
    def test_token_tampering_matrix(self):
        forged = [
            "demo-admin-nobody",        # 伪造账号
            "demo-admin-teacher",       # 角色与库中不一致（提权尝试）
            "demo-student-admin",       # 角色降级伪造同样拒绝
            "demo-superadmin-admin",    # 不存在的角色
            "demo-admin-admin-extra",   # 用户名被解析为 admin-extra，不存在
            "demo-admin-", "demo--admin", "demo-admin", "demo-",
            "Demo-admin-admin",         # 前缀大小写敏感
            "demo-ADMIN-admin",
            "x" * 5000,                 # 超长 token
            "demo-admin-ad min",        # 用户名含空格（原始 Unicode 无法进 HTTP 头）
            "demo-admin-admin ",        # 尾随空格（注：HTTP 头尾空白会被服务器剥离，
        ]                               #  故此项实际等价于真 token，见下单独断言）
        for token in forged[:-1]:
            with self.subTest(token=token[:40]):
                self.assertStatus(401, "GET", "/api/devices", role=None, token=token)
        # 头尾空白在 HTTP 层被剥离，剥离后即真 token——记录此传输层行为。
        self.assertStatus(200, "GET", "/api/devices", role=None, token=forged[-1])

    def test_bearer_scheme_variants(self):
        token = TOKENS["admin"]
        for header, expected in [
                ("Bearer " + token, 200), ("bearer " + token, 200),
                ("BEARER " + token, 200), ("Bearer  " + token, 200),
                ("Bearer\t" + token, 401), ("Basic " + token, 401),
                (token, 401), ("Bearer", 401), ("Bearer ", 401)]:
            with self.subTest(header=header[:20]):
                status, _, _ = STACK.request(
                    "GET", "/api/devices", headers={"Authorization": header})
                self.assertEqual(status, expected)

    def test_login_whitespace_extra_fields_and_repeat(self):
        # 用户名不做 strip：带空格视为不同账号；额外字段被忽略（pydantic 默认）。
        for payload, code in [
                ({"username": " admin", "password": "admin123"}, 401),
                ({"username": "admin ", "password": "admin123"}, 401),
                ({"username": "admin", "password": "admin123 "}, 401),
                ({"username": "аdmin", "password": "admin123"}, 401),  # 西里尔 а
                ({"username": "admin", "password": "admin123", "role": "student"}, 0)]:
            with self.subTest(payload=payload):
                status, body, _ = req("POST", "/api/auth/login", body=payload)
                self.assertEqual((status, body["code"]), (200, code))
        # 设计限制：原型 token 确定性生成、无过期、无登出接口。
        tokens = set()
        for _ in range(3):
            _, body, _ = req("POST", "/api/auth/login",
                             body={"username": "admin", "password": "admin123"})
            tokens.add(body["data"]["token"])
        self.assertEqual(len(tokens), 1)
        self.assertStatus(404, "POST", "/api/auth/logout", role="admin")

    def test_wrong_content_type_matrix(self):
        raw = b'{"username":"admin","password":"admin123"}'
        for ctype, expected in [
                ("application/json", 200),
                ("application/json; charset=utf-8", 200),
                ("text/plain", 422),
                ("application/x-www-form-urlencoded", 422),
                ("application/xml", 422)]:
            with self.subTest(content_type=ctype):
                status, _, _ = req("POST", "/api/auth/login", raw=raw,
                                   headers={"Content-Type": ctype})
                self.assertEqual(status, expected)

    def test_bad_body_shapes_all_write_endpoints(self):
        writes = [("POST", "/api/auth/login", None),
                  ("POST", "/api/devices", "admin"),
                  ("PATCH", "/api/devices/1", "admin"),
                  ("POST", "/api/rules", "admin"),
                  ("PATCH", "/api/rules/1", "admin"),
                  ("POST", "/api/control", "teacher"),
                  ("POST", "/api/attendance/manual", "teacher")]
        for raw in (b"{oops", b"null", b"[]", b"[1,2]", b"123", b'"x"',
                    b"true", b""):
            for method, path, role in writes:
                with self.subTest(raw=raw, method=method, path=path):
                    self.assertStatus(422, method, path, role=role, raw=raw)


class TestReadMatrix(MatrixCase):
    def insert_sensor(self, room, minute, temp):
        db_insert("INSERT INTO sensor_data (room, minute_ts, temp_avg, temp_min,"
                  " temp_max, hum_avg, light_avg, co2_avg, sample_count,"
                  " replayed_count, note) VALUES (?,?,?,?,?,?,?,?,12,0,'')",
                  (room, minute, temp, temp - 1, temp + 1, 45, 300, 800))

    def test_sensor_latest_history_room_isolation_order(self):
        room, other = uniq("mx"), uniq("mx")
        # 乱序插入：latest 应按 minute_ts 取最新，而非插入顺序。
        for minute, temp in [("2026-12-10T10:02", 22), ("2026-12-10T10:00", 20),
                             ("2026-12-10T10:01", 21)]:
            self.insert_sensor(room, minute, temp)
        self.insert_sensor(other, "2026-12-10T12:00", 99)
        status, body, _ = req("GET", f"/api/sensor/latest?room={room}", role="student")
        latest = self.assertEnvelopeOk(status, body)
        self.assertEqual((latest["minute_ts"], latest["temperature"]["avg"]),
                         ("2026-12-10T10:02", 22.0))
        self.assertEqual(set(latest), {"room", "minute_ts", "temperature",
                                       "humidity", "light", "co2",
                                       "sample_count", "replayed_count", "note"})
        # history：minutes 实为返回行数上限（分钟级聚合一行/分钟），升序返回最近 N 行。
        status, body, _ = req("GET", f"/api/sensor/history?room={room}&minutes=2",
                              role="student")
        rows = self.assertEnvelopeOk(status, body)
        self.assertEqual([r["minute_ts"] for r in rows],
                         ["2026-12-10T10:01", "2026-12-10T10:02"])
        status, body, _ = req("GET", f"/api/sensor/history?room={room}&minutes=1440",
                              role="student")
        self.assertEqual(len(self.assertEnvelopeOk(status, body)), 3)

    def test_sensor_history_minutes_and_room_boundaries(self):
        for minutes in ("0", "1441", "-1", "abc", "1.5", "99999999999999999999"):
            with self.subTest(minutes=minutes):
                self.assertStatus(422, "GET",
                                  f"/api/sensor/history?minutes={minutes}",
                                  role="student")
        for room in ("", "不存在的教室", "' OR 1=1 --", "x" * 5000):
            with self.subTest(room=room[:20]):
                q = urllib.parse.quote(room)
                status, body, _ = req("GET", f"/api/sensor/latest?room={q}",
                                      role="student")
                self.assertIsNone(self.assertEnvelopeOk(status, body))
                status, body, _ = req("GET", f"/api/sensor/history?room={q}",
                                      role="student")
                self.assertEqual(self.assertEnvelopeOk(status, body), [])

    def test_focus_latest_history_semantics(self):
        room, other = uniq("mx"), uniq("mx")
        # 后插入但 ts 更旧：latest 按 id（入库顺序）取，而非 ts——记录现行语义。
        db_insert("INSERT INTO focus_record (room, student_label, focus_score, ts, note)"
                  " VALUES (?, 's1', 0.9, '2026-12-10T10:00:00', '')", (room,))
        db_insert("INSERT INTO focus_record (room, student_label, focus_score, ts, note)"
                  " VALUES (?, 's2', 0.5, '2026-12-09T10:00:00', '')", (room,))
        db_insert("INSERT INTO focus_record (room, student_label, focus_score, ts, note)"
                  " VALUES (?, 's3', 0.1, '2026-12-10T11:00:00', '')", (other,))
        status, body, _ = req("GET", f"/api/focus/latest?room={room}", role="student")
        latest = self.assertEnvelopeOk(status, body)
        self.assertEqual((latest["student_label"], latest["focus_score"]), ("s2", 0.5))
        # 设计限制：history 的 minutes 只做范围校验、不按时间窗过滤，
        # 恒返回最近 200 条（升序）。minutes=1 仍返回两条即为此限制的实证。
        status, body, _ = req("GET", f"/api/focus/history?room={room}&minutes=1",
                              role="student")
        rows = self.assertEnvelopeOk(status, body)
        self.assertEqual([r["student_label"] for r in rows], ["s1", "s2"])

    def test_focus_minutes_boundaries_and_empty_room(self):
        for minutes in ("0", "1441", "-5", "abc"):
            with self.subTest(minutes=minutes):
                self.assertStatus(422, "GET",
                                  f"/api/focus/history?minutes={minutes}",
                                  role="student")
        room = uniq("empty")
        status, body, _ = req("GET", f"/api/focus/latest?room={room}", role="student")
        data = self.assertEnvelopeOk(status, body)
        self.assertEqual((data["room"], data["focus_score"], data["ts"]),
                         (room, None, None))
        status, body, _ = req("GET", f"/api/focus/history?room={room}&minutes=1440",
                              role="student")
        self.assertEqual(self.assertEnvelopeOk(status, body), [])

    def test_occupancy_latest_room_isolation_and_empty(self):
        room, other = uniq("mx"), uniq("mx")
        for r, occ in [(room, 30), (room, 25), (other, 99)]:
            db_insert("INSERT INTO occupancy_record (room, occupancy, ts, source)"
                      " VALUES (?, ?, '2026-12-10T10:00:00', 'sensor')", (r, occ))
        status, body, _ = req("GET", f"/api/occupancy/latest?room={room}",
                              role="student")
        self.assertEqual(self.assertEnvelopeOk(status, body)["occupancy"], 25)
        for q_room in (uniq("empty"), "", "' OR 1=1 --", "教" * 100):
            with self.subTest(room=q_room[:20]):
                q = urllib.parse.quote(q_room)
                status, body, _ = req("GET", f"/api/occupancy/latest?room={q}",
                                      role="student")
                data = self.assertEnvelopeOk(status, body)
                self.assertEqual((data["room"], data["occupancy"], data["ts"]),
                                 (q_room, 0, None))

    def test_health_public_and_shape(self):
        for role in (None, "student", "teacher", "admin"):
            with self.subTest(role=role):
                status, body, _ = req("GET", "/api/health", role=role)
                data = self.assertEnvelopeOk(status, body)
                self.assertEqual(set(data), {"broker_connected", "db", "uptime_s"})
                self.assertEqual(data["db"], "ok")
                self.assertGreaterEqual(data["uptime_s"], 0)
        # 公开接口：带伪造 token 也不校验；无关 query 忽略。
        self.assertStatus(200, "GET", "/api/health?junk=1", role=None, token="garbage")
        for method in ("POST", "PUT", "DELETE", "HEAD"):
            with self.subTest(method=method):
                self.assertStatus(405, method, "/api/health", role=None)

    def test_read_endpoints_student_and_no_token_matrix(self):
        paths = ["/api/devices", "/api/rules", "/api/scenes", "/api/alarms",
                 "/api/attendance", "/api/sensor/latest", "/api/sensor/history",
                 "/api/focus/latest", "/api/focus/history",
                 "/api/occupancy/latest", "/api/control/logs"]
        for path in paths:
            with self.subTest(path=path, who="student"):
                status, body, _ = req("GET", path, role="student")
                self.assertEnvelopeOk(status, body)
            with self.subTest(path=path, who="no-token"):
                self.assertStatus(401, "GET", path, role=None)
            with self.subTest(path=path, who="forged"):
                self.assertStatus(401, "GET", path, role=None,
                                  token="demo-admin-nobody")


class TestAlarmsAttendanceMatrix(MatrixCase):
    def test_alarms_filters_matrix(self):
        level = uniq("mxlevel")
        unacked = self.insert_alarm(level, ack=0)
        acked = self.insert_alarm(level, ack=1)
        self.insert_alarm(uniq("other"), ack=0)
        def ids(path):
            status, body, _ = req("GET", path, role="student")
            return [a["id"] for a in self.assertEnvelopeOk(status, body)]
        self.assertEqual(set(ids(f"/api/alarms?level={level}")), {unacked, acked})
        # unacked 仅 1/true/yes（大小写不敏感）生效；其余值不筛选（记录现行语义）。
        for value in ("1", "true", "TRUE", "yes", "Yes"):
            with self.subTest(unacked=value):
                self.assertEqual(ids(f"/api/alarms?level={level}&unacked={value}"),
                                 [unacked])
        for value in ("0", "false", "no", "garbage", ""):
            with self.subTest(unacked=value):
                self.assertEqual(set(ids(f"/api/alarms?level={level}&unacked={value}")),
                                 {unacked, acked})
        # level 精确匹配、大小写敏感；空 level 等价于不筛选；注入串只匹配字面值。
        self.assertEqual(ids(f"/api/alarms?level={level.upper()}"), [])
        self.assertEqual(ids("/api/alarms?level=" + urllib.parse.quote("' OR 1=1 --")), [])
        self.assertTrue({unacked, acked} <= set(ids("/api/alarms?level=")))

    def test_alarms_order_and_200_cap(self):
        level = uniq("caplevel")
        inserted = [self.insert_alarm(level) for _ in range(205)]
        status, body, _ = req("GET", f"/api/alarms?level={level}", role="student")
        rows = self.assertEnvelopeOk(status, body)
        self.assertEqual(len(rows), 200)
        self.assertEqual([r["id"] for r in rows], inserted[-200:][::-1])

    def test_alarm_ack_idempotent_and_ack_at(self):
        aid = self.insert_alarm(uniq("acklevel"))
        first = None
        for role in ("teacher", "admin", "teacher"):
            with self.subTest(role=role):
                status, body, _ = req("PATCH", f"/api/alarms/{aid}/ack", role=role)
                data = self.assertEnvelopeOk(status, body)
                self.assertTrue(data["ack"])
                self.assertIsNotNone(data["ack_at"])
                if first is None:
                    first = data["ack_at"]
                else:  # 重复确认幂等成功，ack_at 只会刷新为不早于首次的时间
                    self.assertGreaterEqual(data["ack_at"], first)

    def test_alarm_ack_id_boundaries_and_permissions(self):
        for alarm_id, expected in [("0", 404), ("-1", 404), ("99999", 404),
                                   (str(INT64_MAX), 404),
                                   (str(INT64_MAX + 1), 422),  # 超 int64 回归：曾 500
                                   ("abc", 422), ("1.5", 422)]:
            with self.subTest(alarm_id=alarm_id):
                self.assertStatus(expected, "PATCH", f"/api/alarms/{alarm_id}/ack",
                                  role="teacher")
        aid = self.insert_alarm(uniq("permlevel"))
        self.assertStatus(403, "PATCH", f"/api/alarms/{aid}/ack", role="student")
        self.assertStatus(401, "PATCH", f"/api/alarms/{aid}/ack", role=None)
        # 无 body 参数的接口忽略请求体（坏 JSON 也不影响）。
        status, body, _ = req("PATCH", f"/api/alarms/{aid}/ack", role="teacher",
                              raw=b"{junk")
        self.assertTrue(self.assertEnvelopeOk(status, body)["ack"])

    def test_attendance_date_filter_matrix_and_cap(self):
        label = uniq("datelabel")
        for date in ("1997-03-04", "1997-03-05"):
            db_insert("INSERT INTO attendance_record (student_label, result,"
                      " confidence, source, date, ts) VALUES (?, 'matched', 0.9,"
                      " 'mqtt', ?, ?)", (label, date, date + "T08:00:00"))
        def rows(path):
            status, body, _ = req("GET", path, role="student")
            return self.assertEnvelopeOk(status, body)
        exact = rows("/api/attendance?date=1997-03-04")
        self.assertEqual([r["student_label"] for r in exact], [label])
        # date 不做格式校验：畸形/注入/带时间后缀均按字面匹配（结果为空）；
        # 空 date 等价于不筛选。记录现行语义。
        for date in ("1997-03-06", "garbage", "2026-13-45", "1997-03-04T08:00:00",
                     "' OR 1=1 --"):
            with self.subTest(date=date):
                q = urllib.parse.quote(date)
                self.assertEqual(rows(f"/api/attendance?date={q}"), [])
        self.assertIn(label, {r["student_label"] for r in rows("/api/attendance?date=")})
        # 200 条上限 + id 倒序。
        cap_label = uniq("caplabel")
        for _ in range(205):
            db_insert("INSERT INTO attendance_record (student_label, result,"
                      " confidence, source, date, ts) VALUES (?, 'matched', NULL,"
                      " 'mqtt', '1996-01-01', '1996-01-01T08:00:00')", (cap_label,))
        capped = rows("/api/attendance?date=1996-01-01")
        self.assertEqual(len(capped), 200)
        self.assertEqual([r["id"] for r in capped],
                         sorted((r["id"] for r in capped), reverse=True))

    def test_attendance_manual_boundaries_defaults(self):
        status, body, _ = req("POST", "/api/attendance/manual", role="teacher",
                              body={"student_label": "  " + uniq("pad") + "  "})
        data = self.assertEnvelopeOk(status, body)
        self.assertEqual((data["result"], data["confidence"], data["source"]),
                         ("manual", None, "manual"))
        self.assertEqual(data["student_label"], data["student_label"].strip())
        for conf in (0, 0.0, 1, 1.0):
            with self.subTest(confidence=conf):
                self.assertStatus(200, "POST", "/api/attendance/manual",
                                  role="admin",
                                  body={"student_label": uniq("c"),
                                        "confidence": conf})
        for payload in ({"student_label": "x", "confidence": -0.0001},
                        {"student_label": "x", "confidence": 1.0001},
                        {"student_label": "   "},
                        {"student_label": "x", "result": "MATCHED"},
                        {"student_label": "x", "result": ""}):
            with self.subTest(payload=payload):
                self.assertStatus(422, "POST", "/api/attendance/manual",
                                  role="teacher", body=payload)
        for result in ("matched", "failed", "manual"):
            with self.subTest(result=result):
                self.assertStatus(200, "POST", "/api/attendance/manual",
                                  role="teacher",
                                  body={"student_label": uniq("r"),
                                        "result": result})
        # pydantic 宽松强制转换（记录现行语义）：字符串/布尔置信度被接受。
        status, body, _ = req("POST", "/api/attendance/manual", role="teacher",
                              body={"student_label": uniq("coerce"),
                                    "confidence": "0.5"})
        self.assertEqual(self.assertEnvelopeOk(status, body)["confidence"], 0.5)


class TestDevicesRulesMatrix(MatrixCase):
    def test_device_create_defaults_and_stripping(self):
        dev = self.make_device(code="  " + uniq("strip") + "  ", name="  设备  ")
        try:
            self.assertEqual((dev["category"], dev["room"], dev["status"],
                              dev["state"]), ("actuator", "101", "online", "off"))
            self.assertEqual(dev["code"], dev["code"].strip())
            self.assertEqual(dev["name"], "设备")
        finally:
            req("DELETE", f"/api/devices/{dev['id']}", role="admin")

    def test_device_create_invalid_matrix(self):
        base = {"code": uniq("bad"), "name": "x", "kind": "light"}
        for over in ({"category": "gateway"}, {"category": "ACTUATOR"},
                     {"status": "broken"}, {"code": "   "}, {"name": ""},
                     {"kind": None}, {"room": ""}, {"state": 123},
                     {"code": True}):
            with self.subTest(over=over):
                self.assertStatus(422, "POST", "/api/devices", role="admin",
                                  body={**base, **over})
        # 额外字段（含 id）被忽略，不能指定主键（防批量赋值）。
        dev = self.make_device(id=99999, evil="x")
        try:
            self.assertNotEqual(dev["id"], 99999)
            self.assertNotIn("evil", dev)
        finally:
            req("DELETE", f"/api/devices/{dev['id']}", role="admin")

    def test_device_patch_boundaries(self):
        dev = self.make_device()
        try:
            for payload in ({"category": "sensor"}, {"status": "offline"},
                            {"room": "202"}, {"state": "on"}, {"kind": "ac"},
                            {"name": "新名"}):
                with self.subTest(payload=payload):
                    status, body, _ = req("PATCH", f"/api/devices/{dev['id']}",
                                          role="admin", body=payload)
                    data = self.assertEnvelopeOk(status, body)
                    for k, v in payload.items():
                        self.assertEqual(data[k], v)
            # code/id 不可经 PATCH 修改：额外字段被忽略且原值不变。
            status, body, _ = req("PATCH", f"/api/devices/{dev['id']}",
                                  role="admin", body={"code": "hacked", "id": 1})
            data = self.assertEnvelopeOk(status, body)
            self.assertEqual((data["id"], data["code"]), (dev["id"], dev["code"]))
            for payload in ({"name": None}, {"category": None}, {"kind": None},
                            {"room": None}, {"status": None}, {"state": None},
                            {"name": "   "}, {"category": "gateway"}):
                with self.subTest(payload=payload):
                    self.assertStatus(422, "PATCH", f"/api/devices/{dev['id']}",
                                      role="admin", body=payload)
        finally:
            req("DELETE", f"/api/devices/{dev['id']}", role="admin")
        for device_id, expected in [("0", 404), ("-1", 404),
                                    (str(INT64_MAX), 404),
                                    (str(INT64_MAX + 1), 422), ("abc", 422)]:
            with self.subTest(device_id=device_id):
                self.assertStatus(expected, "PATCH", f"/api/devices/{device_id}",
                                  role="admin", body={"name": "x"})
        # 校验先于存在性：不存在 id + 非法 body 返回 422 而非 404。
        self.assertStatus(422, "PATCH", "/api/devices/99999", role="admin",
                          body={"name": None})

    def test_device_delete_recreate_same_code(self):
        dev = self.make_device()
        self.assertStatus(200, "DELETE", f"/api/devices/{dev['id']}", role="admin")
        self.assertStatus(404, "PATCH", f"/api/devices/{dev['id']}", role="admin",
                          body={"name": "x"})
        recreated = self.make_device(code=dev["code"])
        try:
            # 同 code 可重建（SQLite 可能复用刚释放的 rowid，不对 id 新旧作断言）。
            self.assertEqual(recreated["code"], dev["code"])
        finally:
            req("DELETE", f"/api/devices/{recreated['id']}", role="admin")
        for device_id, expected in [("0", 404), (str(INT64_MAX), 404),
                                    (str(INT64_MAX + 1), 422)]:
            with self.subTest(device_id=device_id):
                self.assertStatus(expected, "DELETE", f"/api/devices/{device_id}",
                                  role="admin")

    def test_device_overlong_fields(self):
        # 与列长对齐：64/16 恰达上限可建，超 1 即 422（曾无上限、SQLite 静默存入）。
        dev = self.make_device(code="c" * 64, name="n" * 64, kind="k" * 64,
                               room="r" * 16, state="s" * 64)
        req("DELETE", f"/api/devices/{dev['id']}", role="admin")
        for over in ({"code": "c" * 65}, {"name": "n" * 65}, {"kind": "k" * 65},
                     {"room": "r" * 17}, {"state": "s" * 65},
                     {"name": "x" * 5000}):
            with self.subTest(field=list(over)[0]):
                self.assertStatus(422, "POST", "/api/devices", role="admin",
                                  body={"code": uniq("long"), "name": "x",
                                        "kind": "light", **over})

    def test_rule_create_defaults_operators_and_coercion(self):
        rule = self.make_rule()
        try:
            self.assertEqual((rule["enabled"], rule["level"], rule["duration_s"],
                              rule["grace_ticks"]), (True, "warning", None, 0))
        finally:
            req("DELETE", f"/api/rules/{rule['id']}", role="admin")
        for operator in (">", ">=", "<", "<=", "==", "!="):
            with self.subTest(operator=operator):
                r = self.make_rule(conditions=[{"metric": "co2",
                                                "operator": operator,
                                                "value": 1}])
                req("DELETE", f"/api/rules/{r['id']}", role="admin")
        # value 任意 JSON 类型、action device 不校验存在性（记录现行语义）。
        for value in (True, "1000", 0, -1.5):
            with self.subTest(value=value):
                r = self.make_rule(
                    conditions=[{"metric": "smoke", "operator": "==",
                                 "value": value}],
                    actions=[{"device": "no-such-device", "action": "on"}])
                self.assertEqual(r["conditions"][0]["value"], value)
                req("DELETE", f"/api/rules/{r['id']}", role="admin")
        # pydantic 宽松强制转换（记录现行语义）。
        r = self.make_rule(enabled="false", duration_s="60", grace_ticks=True)
        try:
            self.assertEqual((r["enabled"], r["duration_s"], r["grace_ticks"]),
                             (False, 60, 1))
        finally:
            req("DELETE", f"/api/rules/{r['id']}", role="admin")

    def test_rule_create_invalid_matrix(self):
        base = {"name": uniq("bad"),
                "conditions": [{"metric": "co2", "operator": ">", "value": 1}],
                "actions": [{"device": "light", "action": "on"}]}
        cases = [
            {"level": "fatal"}, {"name": "   "}, {"enabled": "maybe"},
            {"enabled": []},
            {"conditions": [{"metric": "", "operator": ">", "value": 1}]},
            {"conditions": [{"metric": "co2", "operator": ">", "value": 1,
                             "hysteresis": -1}]},
            {"conditions": [{"metric": "co2", "operator": ">", "value": 1,
                             "duration_s": -1}]},
            {"actions": [{"device": "", "action": "on"}]},
            {"actions": [{"device": "light", "action": "explode"}]},
            {"actions": [{"device": "light", "action": "on", "params": []}]},
            {"actions": [{"device": "light", "action": "on", "params": "x"}]},
            {"conditions": "co2"}, {"actions": {"device": "light"}},
        ]
        for over in cases:
            with self.subTest(over=str(over)[:60]):
                self.assertStatus(422, "POST", "/api/rules", role="admin",
                                  body={**base, **over})

    def test_rule_patch_boundaries(self):
        rule = self.make_rule(duration_s=60, grace_ticks=2)
        try:
            status, body, _ = req("PATCH", f"/api/rules/{rule['id']}",
                                  role="admin", body={})
            self.assertEqual(self.assertEnvelopeOk(status, body)["duration_s"], 60)
            # duration_s=null 表示清除（唯一允许 null 的 PATCH 字段）。
            status, body, _ = req("PATCH", f"/api/rules/{rule['id']}",
                                  role="admin", body={"duration_s": None})
            self.assertIsNone(self.assertEnvelopeOk(status, body)["duration_s"])
            status, body, _ = req("PATCH", f"/api/rules/{rule['id']}",
                                  role="admin",
                                  body={"actions": [{"device": "ac",
                                                     "action": "set",
                                                     "params": {"temperature": 24}}],
                                        "grace_ticks": 0, "level": "critical",
                                        "id": 1})
            data = self.assertEnvelopeOk(status, body)
            self.assertEqual((data["id"], data["level"], data["grace_ticks"]),
                             (rule["id"], "critical", 0))
            self.assertEqual(data["actions"][0]["device"], "ac")
            for payload in ({"name": None}, {"level": None},
                            {"conditions": None}, {"actions": None},
                            {"grace_ticks": None}, {"conditions": []},
                            {"actions": []}, {"level": "fatal"},
                            {"grace_ticks": -1}, {"duration_s": -1}):
                with self.subTest(payload=payload):
                    self.assertStatus(422, "PATCH", f"/api/rules/{rule['id']}",
                                      role="admin", body=payload)
        finally:
            req("DELETE", f"/api/rules/{rule['id']}", role="admin")
        for rule_id, expected in [("0", 404), ("-1", 404),
                                  (str(INT64_MAX), 404),
                                  (str(INT64_MAX + 1), 422), ("abc", 422)]:
            with self.subTest(rule_id=rule_id):
                self.assertStatus(expected, "PATCH", f"/api/rules/{rule_id}",
                                  role="admin", body={"enabled": False})
                self.assertStatus(expected, "DELETE", f"/api/rules/{rule_id}",
                                  role="admin")
        self.assertStatus(422, "PATCH", "/api/rules/99999", role="admin",
                          body={"enabled": None})

    def test_rule_overlong_and_huge_numbers(self):
        rule = self.make_rule(name="n" * 128, duration_s=INT32_MAX,
                              grace_ticks=INT32_MAX)
        req("DELETE", f"/api/rules/{rule['id']}", role="admin")
        base = {"name": uniq("huge"),
                "conditions": [{"metric": "co2", "operator": ">", "value": 1}],
                "actions": [{"device": "light", "action": "on"}]}
        cases = [{"name": "n" * 129},
                 {"duration_s": INT32_MAX + 1}, {"grace_ticks": 10 ** 30},
                 {"conditions": [{"metric": "m" * 65, "operator": ">",
                                  "value": 1}]},
                 {"conditions": [{"metric": "co2", "operator": ">", "value": 1,
                                  "duration_s": 10 ** 30}]},
                 {"actions": [{"device": "d" * 65, "action": "on"}]}]
        for over in cases:
            with self.subTest(over=str(over)[:50]):
                self.assertStatus(422, "POST", "/api/rules", role="admin",
                                  body={**base, **over})

    def test_rule_duplicate_name_allowed_distinct_ids(self):
        # 设计限制：规则名无唯一约束，重复创建产生两条（无幂等语义）。
        name = uniq("duprule")
        first, second = self.make_rule(name=name), self.make_rule(name=name)
        try:
            self.assertNotEqual(first["id"], second["id"])
        finally:
            for r in (first, second):
                req("DELETE", f"/api/rules/{r['id']}", role="admin")


class TestControlScenesMatrix(MatrixCase):
    def test_control_actuator_vs_sensor_unknown(self):
        for device, expected in [("temp_humidity", 400), ("co2_sensor", 400),
                                 ("no-such", 400), ("LIGHT", 400),
                                 ("", 422), ("   ", 422)]:
            with self.subTest(device=device):
                self.assertStatus(expected, "POST", "/api/control",
                                  role="teacher",
                                  body={"device": device, "action": "on"})
        for action in ("on", "off", "set"):
            with self.subTest(action=action):
                self.assertStatus(200, "POST", "/api/control", role="teacher",
                                  body={"device": " light ", "action": action})
        self.assertStatus(422, "POST", "/api/control", role="teacher",
                          body={"device": "light", "action": "ON"})

    def test_control_params_roundtrip(self):
        params = {"brightness": 80, "nested": {"a": [1, True, None, "中文🎓"]},
                  "big": 10 ** 30, "ratio": 0.5}
        status, body, _ = req("POST", "/api/control", role="teacher",
                              body={"device": "light", "action": "set",
                                    "params": params})
        log_id = self.assertEnvelopeOk(status, body)["log_id"]
        status, body, _ = req("GET", "/api/control/logs?limit=200", role="student")
        mine = [x for x in self.assertEnvelopeOk(status, body) if x["id"] == log_id]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["params"], params)
        self.assertEqual((mine[0]["source"], mine[0]["status"], mine[0]["rule_id"]),
                         ("manual", "pending", None))
        for bad_params in ([], "x", 123, None):
            with self.subTest(params=bad_params):
                self.assertStatus(422, "POST", "/api/control", role="teacher",
                                  body={"device": "light", "action": "on",
                                        "params": bad_params})

    def test_control_logs_limit_boundaries(self):
        for _ in range(3):
            self.assertStatus(200, "POST", "/api/control", role="teacher",
                              body={"device": "light", "action": "on"})
        for limit, expected_len in [("1", 1), ("2", 2), ("200", None),
                                    ("1.0", 1)]:  # 1.0 被宽松强制为 1（记录语义）
            with self.subTest(limit=limit):
                status, body, _ = req("GET", f"/api/control/logs?limit={limit}",
                                      role="student")
                rows = self.assertEnvelopeOk(status, body)
                if expected_len is not None:
                    self.assertEqual(len(rows), expected_len)
                ids = [r["id"] for r in rows]
                self.assertEqual(ids, sorted(ids, reverse=True))
        for limit in ("0", "-1", "201", "abc", "1.5", "99999999999999999999"):
            with self.subTest(limit=limit):
                self.assertStatus(422, "GET", f"/api/control/logs?limit={limit}",
                                  role="student")

    def test_scenes_list_shape_and_repeat_apply_not_idempotent(self):
        status, body, _ = req("GET", "/api/scenes", role="student")
        scenes = self.assertEnvelopeOk(status, body)
        for scene in scenes:
            self.assertEqual(set(scene), {"id", "name", "description", "params"})
            for action in scene["params"]:
                self.assertTrue({"device", "action"} <= set(action))
        scene = scenes[0]
        # 设计限制：无幂等键，重复 apply 每次都新生成一整套控制日志。
        applied = []
        for role in ("teacher", "admin"):
            status, body, _ = req("POST", f"/api/scenes/{scene['id']}/apply",
                                  role=role)
            applied.append(self.assertEnvelopeOk(status, body))
        self.assertTrue(set(applied[0]["log_ids"]).isdisjoint(applied[1]["log_ids"]))
        self.assertEqual(applied[0]["actions"], len(scene["params"]))

    def test_scene_apply_id_boundaries_and_permissions(self):
        for scene_id, expected in [("0", 404), ("-1", 404), ("99999", 404),
                                   (str(INT64_MAX), 404),
                                   (str(INT64_MAX + 1), 422), ("abc", 422)]:
            with self.subTest(scene_id=scene_id):
                self.assertStatus(expected, "POST",
                                  f"/api/scenes/{scene_id}/apply", role="teacher")
        self.assertStatus(403, "POST", "/api/scenes/1/apply", role="student")
        self.assertStatus(401, "POST", "/api/scenes/1/apply", role=None)
        # 无 body 参数的接口忽略请求体。
        self.assertStatus(200, "POST", "/api/scenes/1/apply", role="teacher",
                          raw=b"{junk")

    def test_method_and_route_matrix(self):
        cases = [("PUT", "/api/devices", "admin", 405),
                 ("PATCH", "/api/devices", "admin", 405),
                 ("DELETE", "/api/rules", "admin", 405),
                 ("PUT", "/api/rules/1", "admin", 405),
                 ("GET", "/api/control", "teacher", 405),
                 ("DELETE", "/api/control/logs", "admin", 405),
                 ("POST", "/api/alarms", "teacher", 405),
                 ("DELETE", "/api/attendance", "teacher", 405),
                 ("POST", "/api/sensor/latest", "student", 405),
                 ("POST", "/api/focus/history", "student", 405),
                 ("POST", "/api/occupancy/latest", "student", 405),
                 ("DELETE", "/api/scenes/1/apply", "teacher", 405),
                 ("GET", "/api/nope", "admin", 404),
                 ("GET", "/API/devices", "admin", 404),
                 ("GET", "/api/devices/1", "admin", 405)]  # 无单设备 GET 路由
        for method, path, role, expected in cases:
            with self.subTest(method=method, path=path):
                resp = self.assertStatus(expected, method, path, role=role,
                                         body={} if method in ("PUT", "PATCH",
                                                               "POST") else None)
                # 设计限制：404/405 为 FastAPI 默认 detail 形状，不走信封。
                self.assertIn("detail", resp)
        # 尾随斜杠重定向后可达；GET 带 body 被忽略。
        self.assertStatus(200, "GET", "/api/devices/", role="student")
        self.assertStatus(200, "GET", "/api/devices", role="student",
                          body={"junk": 1})


class TestSecurityRobustness(MatrixCase):
    INJECTION = "x'; DROP TABLE device; --"

    def test_sql_injection_strings_stored_verbatim_tables_intact(self):
        dev = self.make_device(name=self.INJECTION)
        rule = self.make_rule(name=self.INJECTION)
        try:
            self.assertEqual(dev["name"], self.INJECTION)
            self.assertEqual(rule["name"], self.INJECTION)
            status, body, _ = req("POST", "/api/attendance/manual",
                                  role="teacher",
                                  body={"student_label": self.INJECTION})
            self.assertEqual(self.assertEnvelopeOk(status, body)["student_label"],
                             self.INJECTION)
            self.assertStatus(200, "POST", "/api/control", role="teacher",
                              body={"device": "light", "action": "set",
                                    "params": {"q": self.INJECTION}})
        finally:
            req("DELETE", f"/api/devices/{dev['id']}", role="admin")
            req("DELETE", f"/api/rules/{rule['id']}", role="admin")
        # 表未被破坏：种子设备与各列表接口仍正常。
        status, body, _ = req("GET", "/api/devices", role="student")
        codes = {d["code"] for d in self.assertEnvelopeOk(status, body)}
        self.assertIn("light", codes)

    def test_unicode_emoji_rtl_nullbyte_roundtrip(self):
        label = "学生🎓\u202eRTL\u0000尾"
        status, body, _ = req("POST", "/api/attendance/manual", role="teacher",
                              body={"student_label": label})
        self.assertEqual(self.assertEnvelopeOk(status, body)["student_label"], label)
        dev = self.make_device(name="教室🏫设备")
        try:
            self.assertEqual(dev["name"], "教室🏫设备")
        finally:
            req("DELETE", f"/api/devices/{dev['id']}", role="admin")

    def test_xss_and_control_chars_verbatim_json_content_type(self):
        label = "<script>alert(1)</script>\n\t尾"  # 控制字符在中间，strip 不影响
        status, body, _ = req("POST", "/api/attendance/manual", role="teacher",
                              body={"student_label": label})
        self.assertEqual(self.assertEnvelopeOk(status, body)["student_label"], label)
        # 响应为 application/json（浏览器不会按 HTML 执行其中的字符串）。
        request = urllib.request.Request(STACK.base + "/api/attendance")
        request.add_header("Authorization", "Bearer " + TOKENS["student"])
        with urllib.request.urlopen(request, timeout=10) as resp:
            self.assertTrue(resp.headers.get_content_type() == "application/json")

    def test_non_finite_numbers_rejected_no_poisoning(self):
        # NaN/Infinity 不是合法 JSON 数值：曾被接受落库并毒化后续列表接口（500），
        # 或在 422 回显 input 时序列化失败变 500。现一律 422 且列表接口保持可用。
        cases = [
            ("POST", "/api/attendance/manual", "teacher",
             b'{"student_label":"x","confidence":NaN}'),
            ("POST", "/api/attendance/manual", "teacher",
             b'{"student_label":"x","confidence":Infinity}'),
            ("POST", "/api/attendance/manual", "teacher",
             b'{"student_label":"x","confidence":-Infinity}'),
            ("POST", "/api/control", "teacher",
             b'{"device":"light","action":"set","params":{"t":NaN}}'),
            ("POST", "/api/control", "teacher",
             b'{"device":"light","action":"set","params":{"t":[1,{"u":Infinity}]}}'),
            ("POST", "/api/rules", "admin",
             b'{"name":"x","conditions":[{"metric":"co2","operator":">",'
             b'"value":1,"hysteresis":NaN}],'
             b'"actions":[{"device":"light","action":"on"}]}'),
            ("POST", "/api/rules", "admin",
             b'{"name":"x","conditions":[{"metric":"co2","operator":">",'
             b'"value":Infinity}],"actions":[{"device":"light","action":"on"}]}'),
            ("POST", "/api/rules", "admin",
             b'{"name":"x","conditions":[{"metric":"co2","operator":">",'
             b'"value":1}],"actions":[{"device":"light","action":"set",'
             b'"params":{"t":NaN}}]}'),
            ("POST", "/api/devices", "admin",
             b'{"code":"nan-dev","name":NaN,"kind":"light"}'),
        ]
        for method, path, role, raw in cases:
            with self.subTest(path=path, raw=raw[:50]):
                self.assertStatus(422, method, path, role=role, raw=raw)
        for path in ("/api/rules", "/api/control/logs", "/api/attendance",
                     "/api/devices"):
            with self.subTest(path=path):
                status, body, _ = req("GET", path, role="student")
                self.assertEnvelopeOk(status, body)

    def test_overlong_inputs_matrix(self):
        long_str = "x" * 5000
        cases = [
            ("POST", "/api/devices", "admin",
             {"code": long_str, "name": "x", "kind": "light"}),
            ("POST", "/api/rules", "admin",
             {"name": long_str,
              "conditions": [{"metric": "co2", "operator": ">", "value": 1}],
              "actions": [{"device": "light", "action": "on"}]}),
            ("POST", "/api/attendance/manual", "teacher",
             {"student_label": long_str}),
            ("POST", "/api/control", "teacher",
             {"device": long_str, "action": "on"}),
        ]
        for method, path, role, payload in cases:
            with self.subTest(path=path):
                self.assertStatus(422, method, path, role=role, body=payload)
        # 查询参数超长不落库：正常返回空结果/回显，不 500。
        q = "x" * 5000
        status, body, _ = req("GET", f"/api/occupancy/latest?room={q}",
                              role="student")
        self.assertEqual(self.assertEnvelopeOk(status, body)["room"], q)
        self.assertStatus(401, "GET", "/api/devices", role=None, token=q)
        # 设计限制：params 字符串值无长度上限（100KB 可存可读回）。
        status, body, _ = req("POST", "/api/control", role="teacher",
                              body={"device": "light", "action": "set",
                                    "params": {"x": "y" * 100000}})
        log_id = self.assertEnvelopeOk(status, body)["log_id"]
        status, body, _ = req("GET", "/api/control/logs?limit=5", role="admin")
        mine = [x for x in self.assertEnvelopeOk(status, body) if x["id"] == log_id]
        self.assertEqual(len(mine[0]["params"]["x"]), 100000)

    def test_deeply_nested_params(self):
        def nest(depth):
            value = {"leaf": 1}
            for _ in range(depth):
                value = {"a": value}
            return value
        self.assertStatus(200, "POST", "/api/control", role="teacher",
                          body={"device": "light", "action": "set",
                                "params": nest(20)})
        for depth in (150, 500):
            with self.subTest(depth=depth):
                self.assertStatus(422, "POST", "/api/control", role="teacher",
                                  body={"device": "light", "action": "set",
                                        "params": nest(depth)})

    def test_auth_validation_order_and_no_state_change(self):
        status, body, _ = req("GET", "/api/devices", role="admin")
        before = len(self.assertEnvelopeOk(status, body))
        # 设计限制：body 校验先于鉴权/授权，坏 JSON 即使无 token/学生也返回 422；
        # 合法 body 则正常 401/403。两种情况都不产生状态变更。
        self.assertStatus(422, "POST", "/api/devices", role=None, raw=b"{oops")
        self.assertStatus(422, "POST", "/api/devices", role="student", raw=b"{oops")
        payload = {"code": uniq("noauth"), "name": "x", "kind": "light"}
        self.assertStatus(401, "POST", "/api/devices", role=None, body=payload)
        self.assertStatus(403, "POST", "/api/devices", role="student", body=payload)
        status, body, _ = req("GET", "/api/devices", role="admin")
        self.assertEqual(len(self.assertEnvelopeOk(status, body)), before)


class TestConcurrencyIdempotency(MatrixCase):
    def run_concurrent(self, jobs):
        with ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda job: job(), jobs))

    def test_concurrent_duplicate_device_create_one_wins(self):
        code = uniq("race")
        jobs = [lambda i=i: req("POST", "/api/devices", role="admin",
                                body={"code": code, "name": f"n{i}",
                                      "kind": "light"})[0]
                for i in range(8)]
        statuses = self.run_concurrent(jobs)
        # 恰一个成功、其余 400（曾有竞态输家 500），且只落一行。
        self.assertEqual(sorted(statuses), [200] + [400] * 7)
        status, body, _ = req("GET", "/api/devices", role="admin")
        rows = [d for d in self.assertEnvelopeOk(status, body) if d["code"] == code]
        self.assertEqual(len(rows), 1)
        req("DELETE", f"/api/devices/{rows[0]['id']}", role="admin")

    def test_concurrent_delete_exactly_one_200(self):
        dev, rule = self.make_device(), self.make_rule()
        for path in (f"/api/devices/{dev['id']}", f"/api/rules/{rule['id']}"):
            with self.subTest(path=path):
                jobs = [lambda: req("DELETE", path, role="admin")[0]
                        for _ in range(8)]
                statuses = self.run_concurrent(jobs)
                self.assertEqual(sorted(statuses), [200] + [404] * 7)

    def test_concurrent_patch_vs_delete_no_500(self):
        for kind in ("devices", "rules"):
            with self.subTest(kind=kind):
                obj = self.make_device() if kind == "devices" else self.make_rule()
                path = f"/api/{kind}/{obj['id']}"
                patch_body = {"name": "并发改名"} if kind == "devices" \
                    else {"grace_ticks": 3}
                def job(i):
                    if i % 2:
                        return ("delete", req("DELETE", path, role="admin")[0])
                    return ("patch", req("PATCH", path, role="admin",
                                         body=patch_body)[0])
                with ThreadPoolExecutor(max_workers=8) as pool:
                    results = list(pool.map(job, range(8)))
                deletes = [s for k, s in results if k == "delete"]
                patches = [s for k, s in results if k == "patch"]
                self.assertEqual(sorted(deletes), [200, 404, 404, 404])
                self.assertTrue(set(patches) <= {200, 404}, results)
                self.assertStatus(404, "DELETE", path, role="admin")

    def test_concurrent_ack_all_idempotent(self):
        aid = self.insert_alarm(uniq("raceack"))
        jobs = [lambda: req("PATCH", f"/api/alarms/{aid}/ack",
                            role="teacher")[0] for _ in range(8)]
        self.assertEqual(self.run_concurrent(jobs), [200] * 8)

    def test_concurrent_manual_attendance_duplicates_distinct(self):
        # 设计限制：无幂等键，重复补签（含并发）每次都新增一行。
        label = uniq("dupatt")
        jobs = [lambda: req("POST", "/api/attendance/manual", role="teacher",
                            body={"student_label": label}) for _ in range(8)]
        results = self.run_concurrent(jobs)
        ids = [self.assertEnvelopeOk(s, b)["id"] for s, b, _ in results]
        self.assertEqual(len(set(ids)), 8)

    def test_concurrent_control_distinct_logs(self):
        jobs = [lambda: req("POST", "/api/control", role="teacher",
                            body={"device": "light", "action": "on"})
                for _ in range(8)]
        results = self.run_concurrent(jobs)
        datas = [self.assertEnvelopeOk(s, b) for s, b, _ in results]
        self.assertEqual(len({d["log_id"] for d in datas}), 8)
        self.assertTrue(all(d["published"] for d in datas))

    def test_concurrent_patch_same_rule_last_writer_wins(self):
        rule = self.make_rule()
        try:
            jobs = [lambda i=i: req("PATCH", f"/api/rules/{rule['id']}",
                                    role="admin", body={"grace_ticks": i})[0]
                    for i in range(8)]
            self.assertEqual(self.run_concurrent(jobs), [200] * 8)
            status, body, _ = req("GET", "/api/rules", role="admin")
            mine = [r for r in self.assertEnvelopeOk(status, body)
                    if r["id"] == rule["id"]]
            self.assertIn(mine[0]["grace_ticks"], range(8))
        finally:
            req("DELETE", f"/api/rules/{rule['id']}", role="admin")

    def test_repeated_requests_semantics_summary(self):
        # 重复登录/读请求无副作用；重复控制不幂等（新日志）；重复删除第二次 404。
        for _ in range(3):
            self.assertStatus(200, "GET", "/api/devices", role="student")
        log_ids = set()
        for _ in range(2):
            status, body, _ = req("POST", "/api/control", role="teacher",
                                  body={"device": "ac", "action": "off"})
            log_ids.add(self.assertEnvelopeOk(status, body)["log_id"])
        self.assertEqual(len(log_ids), 2)
        dev = self.make_device()
        self.assertStatus(200, "DELETE", f"/api/devices/{dev['id']}", role="admin")
        self.assertStatus(404, "DELETE", f"/api/devices/{dev['id']}", role="admin")


if __name__ == "__main__":
    unittest.main(verbosity=2)
