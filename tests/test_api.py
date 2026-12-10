"""后端 API 功能/等价类测试：隔离 uvicorn + 临时 SQLite + 隔离 amqtt broker。

venv 无 httpx，故不用 FastAPI TestClient；用标准库 urllib 打真实 HTTP，
与部署形态一致。种子账号 admin/teacher/student（见 platform/app/seed.py）。
已知缺陷用 @unittest.expectedFailure 标注（断言为应有行为），见 tests/README.md。
"""
import os
import sqlite3
import sys
import time
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import IsolatedStack

STACK = None
TOKENS = {}


def setUpModule():
    global STACK
    STACK = IsolatedStack().__enter__()
    for user in ("admin", "teacher", "student"):
        TOKENS[user] = STACK.login(user, user + "123")
    # 等 MQTT 连上隔离 broker，published 断言才稳定
    end = time.time() + 10
    while time.time() < end:
        _, body, _ = STACK.request("GET", "/api/health")
        if body and body["data"].get("broker_connected"):
            break
        time.sleep(0.2)


def tearDownModule():
    if STACK is not None:
        STACK.__exit__()


def req(method, path, role=None, body=None, **kw):
    token = TOKENS.get(role) if role else kw.pop("token", None)
    return STACK.request(method, path, token=token, body=body, **kw)


def uniq(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


class ApiCase(unittest.TestCase):
    def assertEnvelopeOk(self, status, body):
        self.assertEqual(status, 200, body)
        self.assertEqual(body.get("code"), 0, body)
        return body["data"]


class TestAuth(ApiCase):
    def test_login_success_each_role(self):
        for user in ("admin", "teacher", "student"):
            with self.subTest(user=user):
                status, body, _ = req("POST", "/api/auth/login",
                                      body={"username": user,
                                            "password": user + "123"})
                data = self.assertEnvelopeOk(status, body)
                self.assertEqual(data["role"], user)
                self.assertEqual(data["username"], user)
                self.assertTrue(data["token"].startswith(f"demo-{user}-"))

    def test_login_wrong_password_envelope_401(self):
        # 现行口径：HTTP 200 + 信封 code=401（前端按 code!=0 抛错），非 HTTP 401。
        status, body, _ = req("POST", "/api/auth/login",
                              body={"username": "admin", "password": "wrong"})
        self.assertEqual(status, 200)
        self.assertEqual(body["code"], 401)
        self.assertIsNone(body["data"])

    def test_login_empty_and_unknown_user(self):
        for payload in ({"username": "", "password": ""},
                        {"username": "nobody", "password": "x"},
                        {"username": "admin", "password": ""},
                        {"username": "", "password": "admin123"}):
            with self.subTest(payload=payload):
                status, body, _ = req("POST", "/api/auth/login", body=payload)
                self.assertEqual(body["code"], 401)

    def test_login_case_sensitive(self):
        for payload in ({"username": "Admin", "password": "admin123"},
                        {"username": "admin", "password": "Admin123"}):
            status, body, _ = req("POST", "/api/auth/login", body=payload)
            self.assertEqual(body["code"], 401, payload)

    def test_login_missing_null_and_bad_json_422(self):
        status, _, _ = req("POST", "/api/auth/login", body={"username": "admin"})
        self.assertEqual(status, 422)
        status, _, _ = req("POST", "/api/auth/login",
                           body={"username": None, "password": None})
        self.assertEqual(status, 422)
        status, _, _ = req("POST", "/api/auth/login", raw=b"{oops")
        self.assertEqual(status, 422)

    def test_login_injection_and_long_input_no_500(self):
        for payload in ({"username": "' OR 1=1 --", "password": "x"},
                        {"username": "a" * 10000, "password": "b" * 10000},
                        {"username": "管理员", "password": "密码"}):
            status, body, _ = req("POST", "/api/auth/login", body=payload)
            self.assertEqual(status, 200)
            self.assertEqual(body["code"], 401)

    def test_unauthorized_variants_401(self):
        status, body, _ = req("GET", "/api/devices")
        self.assertEqual((status, body["code"]), (401, 401))
        status, _, _ = req("GET", "/api/devices", token="garbage")
        self.assertEqual(status, 401)
        status, _, _ = req("GET", "/api/devices", token="demo-")
        self.assertEqual(status, 401)
        # 无 Bearer 前缀
        status, _, _ = STACK.request(
            "GET", "/api/devices",
            headers={"Authorization": TOKENS["admin"]})
        self.assertEqual(status, 401)


class TestPermissions(ApiCase):
    READ_PATHS = ["/api/devices", "/api/rules", "/api/scenes", "/api/alarms",
                  "/api/attendance", "/api/sensor/latest", "/api/focus/latest",
                  "/api/occupancy/latest", "/api/control/logs"]

    def test_student_read_only_all_gets_ok(self):
        for path in self.READ_PATHS:
            with self.subTest(path=path):
                status, body, _ = req("GET", path, role="student")
                self.assertEnvelopeOk(status, body)

    def test_student_writes_forbidden(self):
        writes = [("POST", "/api/devices", {"code": uniq("s"), "name": "x", "kind": "light"}),
                  ("PATCH", "/api/devices/1", {"name": "x"}),
                  ("DELETE", "/api/devices/1", None),
                  ("POST", "/api/rules", {"name": "x", "conditions": [], "actions": []}),
                  ("PATCH", "/api/rules/1", {"enabled": False}),
                  ("DELETE", "/api/rules/1", None),
                  ("POST", "/api/control", {"device": "light", "action": "on"}),
                  ("POST", "/api/scenes/1/apply", None),
                  ("PATCH", "/api/alarms/1/ack", None),
                  ("POST", "/api/attendance/manual", {"student_label": "演示样本-01"})]
        for method, path, body in writes:
            with self.subTest(method=method, path=path):
                status, resp, _ = req(method, path, role="student", body=body)
                self.assertEqual(status, 403, resp)
                self.assertEqual(resp["code"], 403)

    def test_teacher_cannot_manage_devices_or_rules(self):
        for method, path, body in [
                ("POST", "/api/devices", {"code": uniq("t"), "name": "x", "kind": "light"}),
                ("PATCH", "/api/devices/1", {"name": "x"}),
                ("DELETE", "/api/devices/1", None),
                ("POST", "/api/rules", {"name": "x", "conditions": [], "actions": []}),
                ("PATCH", "/api/rules/1", {"enabled": False}),
                ("DELETE", "/api/rules/1", None)]:
            with self.subTest(method=method, path=path):
                status, _, _ = req(method, path, role="teacher", body=body)
                self.assertEqual(status, 403)

    def test_no_token_on_each_router_401(self):
        for path in self.READ_PATHS:
            with self.subTest(path=path):
                status, _, _ = req("GET", path)
                self.assertEqual(status, 401)


class TestDevices(ApiCase):
    def create_device(self):
        code = uniq("dev")
        status, body, _ = req("POST", "/api/devices", role="admin", body={
            "code": code, "name": "测试设备", "category": "actuator",
            "kind": "light", "room": "101", "status": "online", "state": "off"})
        return self.assertEnvelopeOk(status, body)

    def test_seeded_devices_present(self):
        status, body, _ = req("GET", "/api/devices", role="student")
        devices = self.assertEnvelopeOk(status, body)
        codes = {d["code"] for d in devices}
        self.assertTrue({"temp_humidity", "light_sensor", "co2_sensor",
                         "pir_sensor", "smoke_sensor", "light", "ac",
                         "fresh_air", "projector", "curtain"} <= codes)

    def test_device_crud_roundtrip(self):
        dev = self.create_device()
        try:
            status, body, _ = req("PATCH", f"/api/devices/{dev['id']}",
                                  role="admin",
                                  body={"name": "改名设备", "state": "on"})
            updated = self.assertEnvelopeOk(status, body)
            self.assertEqual(updated["name"], "改名设备")
            self.assertEqual(updated["state"], "on")
            self.assertEqual(updated["code"], dev["code"])  # 未传字段不变
            status, body, _ = req("PATCH", f"/api/devices/{dev['id']}",
                                  role="admin", body={})
            self.assertEqual(self.assertEnvelopeOk(status, body)["name"], "改名设备")
        finally:
            status, body, _ = req("DELETE", f"/api/devices/{dev['id']}", role="admin")
            self.assertEqual(self.assertEnvelopeOk(status, body),
                             {"deleted": dev["id"]})
        status, _, _ = req("DELETE", f"/api/devices/{dev['id']}", role="admin")
        self.assertEqual(status, 404)  # 重复删除

    def test_device_duplicate_code_400(self):
        status, body, _ = req("POST", "/api/devices", role="admin", body={
            "code": "light", "name": "x", "kind": "light"})
        self.assertEqual(status, 400)
        self.assertEqual(body["code"], 400)

    def test_device_not_found_and_bad_id(self):
        for method, path in [("PATCH", "/api/devices/99999"),
                             ("DELETE", "/api/devices/99999")]:
            status, body, _ = req(method, path, role="admin", body={"name": "x"})
            self.assertEqual(status, 404)
            self.assertEqual(body["code"], 404)
        status, _, _ = req("PATCH", "/api/devices/abc", role="admin",
                           body={"name": "x"})
        self.assertEqual(status, 422)

    def test_device_create_missing_or_wrong_type_422(self):
        status, _, _ = req("POST", "/api/devices", role="admin",
                           body={"code": uniq("d"), "name": "x"})  # 缺 kind
        self.assertEqual(status, 422)
        status, _, _ = req("POST", "/api/devices", role="admin", body={
            "code": ["not", "str"], "name": "x", "kind": "light"})
        self.assertEqual(status, 422)


class TestRules(ApiCase):
    def test_seeded_rules_content(self):
        status, body, _ = req("GET", "/api/rules", role="student")
        rules = self.assertEnvelopeOk(status, body)
        by_name = {r["name"]: r for r in rules}
        self.assertIn("CO2超标开新风", by_name)
        self.assertEqual(by_name["CO2超标开新风"]["conditions"][0]["hysteresis"], 50)
        empty = by_name["无人10分钟关灯关空调"]
        self.assertEqual((empty["duration_s"], empty["grace_ticks"]), (600, 2))

    def test_rule_crud_roundtrip(self):
        status, body, _ = req("POST", "/api/rules", role="admin", body={
            "name": uniq("rule"), "enabled": True, "level": "warning",
            "conditions": [{"metric": "co2", "operator": ">", "value": 1500,
                            "hysteresis": 100}],
            "actions": [{"device": "fresh_air", "action": "on", "params": {}}],
            "duration_s": 60, "grace_ticks": 1})
        created = self.assertEnvelopeOk(status, body)
        try:
            self.assertEqual(created["conditions"][0]["hysteresis"], 100)
            self.assertEqual((created["duration_s"], created["grace_ticks"]), (60, 1))
            status, body, _ = req("PATCH", f"/api/rules/{created['id']}",
                                  role="admin", body={"enabled": False})
            self.assertFalse(self.assertEnvelopeOk(status, body)["enabled"])
            status, body, _ = req("PATCH", f"/api/rules/{created['id']}",
                                  role="admin", body={
                                      "conditions": [{"metric": "light",
                                                      "operator": "<",
                                                      "value": 200}]})
            patched = self.assertEnvelopeOk(status, body)
            self.assertEqual(patched["conditions"][0]["metric"], "light")
            self.assertFalse(patched["enabled"])  # 未传字段不变
        finally:
            status, body, _ = req("DELETE", f"/api/rules/{created['id']}", role="admin")
            self.assertEqual(self.assertEnvelopeOk(status, body),
                             {"deleted": created["id"]})

    def test_rule_not_found_and_bad_payload(self):
        status, _, _ = req("PATCH", "/api/rules/99999", role="admin",
                           body={"enabled": False})
        self.assertEqual(status, 404)
        status, _, _ = req("DELETE", "/api/rules/99999", role="admin")
        self.assertEqual(status, 404)
        status, _, _ = req("POST", "/api/rules", role="admin",
                           body={"name": "x"})  # 缺 conditions/actions
        self.assertEqual(status, 422)
        status, _, _ = req("POST", "/api/rules", role="admin", body={
            "name": "x", "conditions": [{"metric": "co2"}], "actions": []})
        self.assertEqual(status, 422)  # 条件缺 operator/value


class TestControlAndScenes(ApiCase):
    def test_teacher_manual_control_and_log(self):
        status, body, _ = req("POST", "/api/control", role="teacher", body={
            "device": "light", "action": "on", "params": {"brightness": 80}})
        data = self.assertEnvelopeOk(status, body)
        self.assertEqual(data["status"], "pending")
        self.assertTrue(data["published"])  # 隔离 broker 已连接
        status, body, _ = req("GET", "/api/control/logs?limit=50", role="student")
        logs = self.assertEnvelopeOk(status, body)
        mine = [x for x in logs if x["id"] == data["log_id"]]
        self.assertEqual(len(mine), 1)
        self.assertEqual((mine[0]["source"], mine[0]["params"]["brightness"]),
                         ("manual", 80))

    def test_admin_control_params_optional(self):
        status, body, _ = req("POST", "/api/control", role="admin",
                              body={"device": "ac", "action": "off"})
        self.assertEnvelopeOk(status, body)

    def test_control_missing_fields_422(self):
        status, _, _ = req("POST", "/api/control", role="teacher",
                           body={"device": "light"})
        self.assertEqual(status, 422)

    def test_control_logs_limit(self):
        status, body, _ = req("GET", "/api/control/logs?limit=1", role="admin")
        self.assertEqual(len(self.assertEnvelopeOk(status, body)), 1)
        status, _, _ = req("GET", "/api/control/logs?limit=abc", role="admin")
        self.assertEqual(status, 422)

    def test_scenes_list_and_apply(self):
        status, body, _ = req("GET", "/api/scenes", role="student")
        scenes = self.assertEnvelopeOk(status, body)
        names = {s["name"] for s in scenes}
        self.assertTrue({"上课模式", "下课模式"} <= names)
        scene = [s for s in scenes if s["name"] == "上课模式"][0]
        status, body, _ = req("POST", f"/api/scenes/{scene['id']}/apply",
                              role="teacher")
        data = self.assertEnvelopeOk(status, body)
        self.assertEqual(data["actions"], 4)
        self.assertEqual(len(data["log_ids"]), 4)
        status, body, _ = req("GET", "/api/control/logs?limit=50", role="admin")
        scene_logs = [x for x in self.assertEnvelopeOk(status, body)
                      if x["id"] in data["log_ids"]]
        self.assertTrue(all(x["source"] == "scene" for x in scene_logs))

    def test_apply_unknown_scene_404(self):
        status, body, _ = req("POST", "/api/scenes/99999/apply", role="teacher")
        self.assertEqual(status, 404)
        self.assertEqual(body["code"], 404)


class TestAlarmsAttendance(ApiCase):
    def insert_alarm(self, level="warning", type_="co2_high"):
        con = sqlite3.connect(STACK.db_path)
        try:
            cur = con.execute(
                "INSERT INTO alarm_record (room, level, type, message, value, ts, ack)"
                " VALUES ('101', ?, ?, '测试告警', 1120, '2026-12-10T10:00:00', 0)",
                (level, type_))
            con.commit()
            return cur.lastrowid
        finally:
            con.close()

    def test_alarm_ack_flow_and_filters(self):
        aid = self.insert_alarm()
        other = self.insert_alarm(level="critical", type_="smoke")
        status, body, _ = req("GET", "/api/alarms?unacked=1", role="student")
        unacked_ids = {a["id"] for a in self.assertEnvelopeOk(status, body)}
        self.assertTrue({aid, other} <= unacked_ids)
        status, body, _ = req("GET", "/api/alarms?level=critical", role="student")
        crit = self.assertEnvelopeOk(status, body)
        self.assertTrue(all(a["level"] == "critical" for a in crit))
        self.assertIn(other, {a["id"] for a in crit})

        status, body, _ = req("PATCH", f"/api/alarms/{aid}/ack", role="teacher")
        acked = self.assertEnvelopeOk(status, body)
        self.assertTrue(acked["ack"])
        self.assertIsNotNone(acked["ack_at"])
        # 重复确认幂等
        status, body, _ = req("PATCH", f"/api/alarms/{aid}/ack", role="admin")
        self.assertTrue(self.assertEnvelopeOk(status, body)["ack"])
        status, body, _ = req("GET", "/api/alarms?unacked=true", role="student")
        self.assertNotIn(aid, {a["id"] for a in self.assertEnvelopeOk(status, body)})

    def test_ack_unknown_alarm_404(self):
        status, _, _ = req("PATCH", "/api/alarms/99999/ack", role="teacher")
        self.assertEqual(status, 404)

    def test_manual_attendance_and_list_filter(self):
        label = uniq("演示样本")
        status, body, _ = req("POST", "/api/attendance/manual", role="teacher",
                              body={"student_label": label, "result": "manual",
                                    "confidence": 0.9})
        created = self.assertEnvelopeOk(status, body)
        self.assertEqual(created["source"], "manual")
        status, body, _ = req("GET", f"/api/attendance?date={created['date']}",
                              role="student")
        rows = self.assertEnvelopeOk(status, body)
        self.assertIn(label, {r["student_label"] for r in rows})
        status, body, _ = req("GET", "/api/attendance?date=1999-01-01",
                              role="student")
        self.assertEqual(self.assertEnvelopeOk(status, body), [])


class TestReadEndpoints(ApiCase):
    def test_health(self):
        status, body, _ = req("GET", "/api/health")
        data = self.assertEnvelopeOk(status, body)
        self.assertEqual(data["db"], "ok")
        self.assertTrue(data["broker_connected"])
        self.assertIsInstance(data["uptime_s"], int)

    def test_sensor_empty_state_and_minutes_bounds(self):
        status, body, _ = req("GET", "/api/sensor/latest", role="student")
        self.assertIsNone(self.assertEnvelopeOk(status, body))
        for minutes in (1, 60, 1440):
            status, body, _ = req("GET", f"/api/sensor/history?minutes={minutes}",
                                  role="student")
            self.assertEqual(self.assertEnvelopeOk(status, body), [])
        for minutes in (0, 1441, -1):
            status, _, _ = req("GET", f"/api/sensor/history?minutes={minutes}",
                               role="student")
            self.assertEqual(status, 422, minutes)

    def test_focus_and_occupancy_empty_state(self):
        status, body, _ = req("GET", "/api/focus/latest", role="student")
        self.assertIsNone(self.assertEnvelopeOk(status, body)["focus_score"])
        status, body, _ = req("GET", "/api/focus/history?minutes=60", role="student")
        self.assertEqual(self.assertEnvelopeOk(status, body), [])
        status, _, _ = req("GET", "/api/focus/history?minutes=0", role="student")
        self.assertEqual(status, 422)
        status, body, _ = req("GET", "/api/occupancy/latest", role="student")
        self.assertEqual(self.assertEnvelopeOk(status, body)["occupancy"], 0)
        status, body, _ = req("GET", "/api/occupancy/latest?room=999", role="student")
        self.assertEqual(self.assertEnvelopeOk(status, body)["room"], "999")

    def test_unknown_route_and_wrong_method(self):
        status, _, _ = req("GET", "/api/nope", role="admin")
        self.assertEqual(status, 404)
        status, _, _ = req("GET", "/api/auth/login")
        self.assertEqual(status, 405)


class TestSensorOverride(ApiCase):
    def test_teacher_admin_override_published_and_logged(self):
        for role in ("teacher", "admin"):
            with self.subTest(role=role):
                status, body, _ = req("POST", "/api/sensor/override", role=role,
                                      body={"metric": "co2", "value": 1200})
                data = self.assertEnvelopeOk(status, body)
                self.assertTrue(data["published"])
                self.assertIsInstance(data["log_id"], int)

    def test_student_override_forbidden(self):
        status, body, _ = req("POST", "/api/sensor/override", role="student",
                              body={"metric": "co2", "value": 1200})
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], 403)

    def test_override_validation_and_reset(self):
        for payload in ({"metric": "co2", "value": 99999},
                        {"metric": "light", "value": "dark"},
                        {"metric": "occupancy", "value": 1.5},
                        {"metric": "smoke", "value": "yes"},
                        {"metric": "unknown", "value": 1},
                        {"value": 1},
                        {"metric": "co2", "value": 1200, "reset": True}):
            with self.subTest(payload=payload):
                status, _, _ = req("POST", "/api/sensor/override",
                                   role="teacher", body=payload)
                self.assertEqual(status, 422)
        status, body, _ = req("POST", "/api/sensor/override", role="teacher",
                              body={"reset": True})
        data = self.assertEnvelopeOk(status, body)
        self.assertTrue(data["reset"])
        self.assertTrue(data["published"])


class TestKnownDefects(ApiCase):
    """断言为应有行为；当前实现达不到，记 expected failure。修复后请删标记。"""

    def test_forged_demo_token_should_be_rejected(self):
        # auth.py 原型 token 只解析不验签/不查库：伪造 demo-admin-* 可直接写。
        status, _, _ = req("GET", "/api/devices", token="demo-admin-nobody")
        self.assertEqual(status, 401)

    def test_patch_device_null_should_be_422_not_500(self):
        status, body, _ = req("POST", "/api/devices", role="admin", body={
            "code": uniq("nulldev"), "name": "x", "kind": "light"})
        dev = self.assertEnvelopeOk(status, body)
        try:
            status, _, _ = req("PATCH", f"/api/devices/{dev['id']}",
                               role="admin", body={"name": None})
            self.assertEqual(status, 422)
        finally:
            req("DELETE", f"/api/devices/{dev['id']}", role="admin")

    def test_patch_rule_null_enabled_should_be_422_not_500(self):
        status, _, _ = req("PATCH", "/api/rules/1", role="admin",
                           body={"enabled": None})
        self.assertEqual(status, 422)

    def test_create_device_empty_fields_should_be_422(self):
        status, body, _ = req("POST", "/api/devices", role="admin",
                              body={"code": "", "name": "", "kind": ""})
        if status == 200:  # 清理误建行，避免污染同套件其它断言
            req("DELETE", f"/api/devices/{body['data']['id']}", role="admin")
        self.assertEqual(status, 422)

    def test_create_rule_empty_conditions_actions_should_be_422(self):
        status, body, _ = req("POST", "/api/rules", role="admin", body={
            "name": uniq("emptyrule"), "conditions": [], "actions": []})
        if status == 200:
            req("DELETE", f"/api/rules/{body['data']['id']}", role="admin")
        self.assertEqual(status, 422)

    def test_create_rule_unknown_operator_should_be_422(self):
        status, body, _ = req("POST", "/api/rules", role="admin", body={
            "name": uniq("badop"),
            "conditions": [{"metric": "co2", "operator": "~=", "value": 1}],
            "actions": [{"device": "light", "action": "on"}]})
        if status == 200:
            req("DELETE", f"/api/rules/{body['data']['id']}", role="admin")
        self.assertEqual(status, 422)

    def test_create_rule_negative_duration_grace_should_be_422(self):
        status, body, _ = req("POST", "/api/rules", role="admin", body={
            "name": uniq("negdur"),
            "conditions": [{"metric": "co2", "operator": ">", "value": 1}],
            "actions": [{"device": "light", "action": "on"}],
            "duration_s": -5, "grace_ticks": -2})
        if status == 200:
            req("DELETE", f"/api/rules/{body['data']['id']}", role="admin")
        self.assertEqual(status, 422)

    def test_control_unknown_device_action_should_be_rejected(self):
        status, _, _ = req("POST", "/api/control", role="teacher",
                           body={"device": "nope", "action": "explode"})
        self.assertIn(status, (400, 422))

    def test_manual_attendance_invalid_values_should_be_422(self):
        status, _, _ = req("POST", "/api/attendance/manual", role="teacher",
                           body={"student_label": "", "result": "bogus",
                                 "confidence": 9.9})
        self.assertEqual(status, 422)

    def test_control_logs_negative_limit_should_be_422(self):
        status, _, _ = req("GET", "/api/control/logs?limit=-1", role="admin")
        self.assertEqual(status, 422)


if __name__ == "__main__":
    unittest.main(verbosity=2)
