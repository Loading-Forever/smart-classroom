"""组件测试：规则引擎 / local_store / pre_scheduler / self_check /
focus_sim（系数 0.03 报告口径）/ face_match / device_control / sensor_sim。

全部用临时文件/内存对象，不碰 gateway/data 与 platform/data。
已知产品缺陷用 @unittest.expectedFailure 标注：断言写的是“应有行为”，
当前实现达不到时记为 expected failure（不算套件失败），修复后会变成
unexpected success 提醒更新测试。缺陷清单见 tests/README.md。
"""
import json
import os
import random
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gateway.beijing_time import now_beijing
from gateway.device_control import DeviceControl
from gateway.face_match import SAMPLES, AttendanceSimulator, make_event
from gateway.focus_sim import WINDOW, FocusSim
from gateway.local_store import LocalStore
from gateway.pre_scheduler import PREP_ACTIONS, check_due, load_schedule, prep_minutes
from gateway.rule_engine import RuleEngine
from gateway.self_check import ACTUATORS, run_self_check
from gateway.sensor_sim import SensorSim

T0 = 1700000000.0


def rule(rid=1, metric="co2", operator=">", value=1000, **kw):
    r = {"id": rid, "name": f"R{rid}", "enabled": True,
         "conditions": [{"metric": metric, "operator": operator, "value": value}],
         "actions": [{"device": "fresh_air", "action": "on", "params": {}}]}
    r.update(kw)
    return r


class EngineCase(unittest.TestCase):
    def make_engine(self, rules, time_scale=1):
        fd, path = tempfile.mkstemp(suffix=".json")
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"rules": rules}, f, ensure_ascii=False)
        self.rules_path = path
        return RuleEngine(path, time_scale=time_scale)

    def rewrite_rules(self, rules):
        with open(self.rules_path, "w", encoding="utf-8") as f:
            json.dump({"rules": rules}, f, ensure_ascii=False)

    @staticmethod
    def ids(events):
        return [e["rule"]["id"] for e in events]


class TestRuleEngineBasics(EngineCase):
    def test_disabled_rule_never_fires(self):
        e = self.make_engine([rule(enabled=False)])
        self.assertEqual(self.ids(e.evaluate({"co2": 5000}, now=T0)), [])

    def test_missing_enabled_defaults_to_enabled(self):
        r = rule()
        del r["enabled"]
        e = self.make_engine([r])
        self.assertEqual(self.ids(e.evaluate({"co2": 1001}, now=T0)), [1])

    def test_missing_metric_no_fire_no_crash(self):
        e = self.make_engine([rule()])
        self.assertEqual(self.ids(e.evaluate({"light": 100}, now=T0)), [])
        self.assertEqual(self.ids(e.evaluate({}, now=T0)), [])

    def test_unknown_operator_no_fire_no_crash(self):
        e = self.make_engine([rule(operator="~=")])
        self.assertEqual(self.ids(e.evaluate({"co2": 5000}, now=T0)), [])

    def test_type_mismatch_no_fire_no_crash(self):
        e = self.make_engine([rule()])
        self.assertEqual(self.ids(e.evaluate({"co2": "high"}, now=T0)), [])
        self.assertEqual(self.ids(e.evaluate({"co2": None}, now=T0)), [])

    def test_threshold_boundaries_all_operators(self):
        cases = [(">", 1000, 1000, False), (">", 1000, 1001, True),
                 (">=", 1000, 999, False), (">=", 1000, 1000, True),
                 ("<", 300, 300, False), ("<", 300, 299, True),
                 ("<=", 300, 301, False), ("<=", 300, 300, True),
                 ("==", 0, 0, True), ("==", 0, 1, False),
                 ("!=", 0, 0, False), ("!=", 0, 1, True)]
        for op, target, value, should_fire in cases:
            with self.subTest(op=op, target=target, value=value):
                e = self.make_engine([rule(operator=op, value=target)])
                fired = self.ids(e.evaluate({"co2": value}, now=T0)) == [1]
                self.assertEqual(fired, should_fire)

    def test_and_conditions_all_must_hold(self):
        r = rule()
        r["conditions"] = [{"metric": "co2", "operator": ">", "value": 1000},
                           {"metric": "occupancy", "operator": ">", "value": 0}]
        e = self.make_engine([r])
        self.assertEqual(self.ids(e.evaluate({"co2": 1200, "occupancy": 0}, now=T0)), [])
        self.assertEqual(self.ids(e.evaluate({"co2": 1200, "occupancy": 5}, now=T0)), [1])

    def test_empty_conditions_should_not_fire(self):
        # 缺陷：conditions=[] 时 all([])=True，规则无条件触发。
        e = self.make_engine([rule(conditions=[])])
        self.assertEqual(self.ids(e.evaluate({"co2": 1}, now=T0)), [])

    def test_bool_condition_smoke(self):
        e = self.make_engine([rule(rid=6, metric="smoke", operator="==", value=True)])
        self.assertEqual(self.ids(e.evaluate({"smoke": False}, now=T0)), [])
        events = e.evaluate({"smoke": True}, now=T0 + 5)
        self.assertEqual(self.ids(events), [6])
        self.assertEqual(events[0]["alarm"]["level"], "critical")  # 默认告警映射

    def test_rising_edge_and_reset_refire(self):
        e = self.make_engine([rule()])
        self.assertEqual(self.ids(e.evaluate({"co2": 1100}, now=T0)), [1])
        self.assertEqual(self.ids(e.evaluate({"co2": 1200}, now=T0 + 5)), [])   # 不重复
        self.assertEqual(self.ids(e.evaluate({"co2": 900}, now=T0 + 10)), [])   # 复位
        self.assertEqual(self.ids(e.evaluate({"co2": 1100}, now=T0 + 15)), [1])  # 再触发

    def test_event_payload_and_default_alarm(self):
        e = self.make_engine([rule()])  # id=1 无 alarm 字段 -> 默认映射
        (event,) = e.evaluate({"co2": 1120}, now=T0)
        self.assertEqual(event["value"], 1120)
        self.assertEqual(event["actions"][0]["device"], "fresh_air")
        self.assertEqual(event["alarm"]["type"], "co2_high")
        alarm = RuleEngine.format_alarm(event["alarm"], event["value"])
        self.assertIn("1120", alarm["message"])

    def test_custom_alarm_takes_precedence_and_format_fallback(self):
        e = self.make_engine([rule(alarm={"level": "info", "type": "x",
                                          "message": "值 {value}"})])
        (event,) = e.evaluate({"co2": 1001}, now=T0)
        self.assertEqual(event["alarm"]["type"], "x")
        self.assertIsNone(RuleEngine.format_alarm(None, 1))
        bad = RuleEngine.format_alarm({"message": "{nope}"}, 1)
        self.assertEqual(bad["message"], "{nope}")  # 模板坏时原样返回不崩


class TestRuleEngineHysteresis(EngineCase):
    def test_hysteresis_greater_than_band(self):
        r = rule()
        r["conditions"][0]["hysteresis"] = 50
        e = self.make_engine([r])
        self.assertEqual(self.ids(e.evaluate({"co2": 1008}, now=T0)), [1])
        self.assertEqual(self.ids(e.evaluate({"co2": 990}, now=T0 + 5)), [])   # 保持带
        self.assertEqual(self.ids(e.evaluate({"co2": 1010}, now=T0 + 10)), [])  # 带内回升不重发
        self.assertEqual(self.ids(e.evaluate({"co2": 951}, now=T0 + 15)), [])   # 仍在带内
        self.assertEqual(self.ids(e.evaluate({"co2": 950}, now=T0 + 20)), [])   # 边界复位
        self.assertEqual(self.ids(e.evaluate({"co2": 1001}, now=T0 + 25)), [1])

    def test_hysteresis_less_than_band(self):
        r = rule(rid=2, metric="light", operator="<", value=300)
        r["conditions"][0]["hysteresis"] = 50
        e = self.make_engine([r])
        self.assertEqual(self.ids(e.evaluate({"light": 229}, now=T0)), [2])
        self.assertEqual(self.ids(e.evaluate({"light": 320}, now=T0 + 5)), [])
        self.assertEqual(self.ids(e.evaluate({"light": 349}, now=T0 + 10)), [])
        self.assertEqual(self.ids(e.evaluate({"light": 350}, now=T0 + 15)), [])  # 边界复位
        self.assertEqual(self.ids(e.evaluate({"light": 250}, now=T0 + 20)), [2])

    def test_untriggered_inside_band_stays_untriggered(self):
        r = rule()
        r["conditions"][0]["hysteresis"] = 50
        e = self.make_engine([r])
        self.assertEqual(self.ids(e.evaluate({"co2": 980}, now=T0)), [])
        self.assertEqual(self.ids(e.evaluate({"co2": 1000}, now=T0 + 5)), [])

    def test_invalid_hysteresis_falls_back_to_zero(self):
        r = rule()
        r["conditions"][0]["hysteresis"] = "abc"
        e = self.make_engine([r])
        self.assertEqual(self.ids(e.evaluate({"co2": 1001}, now=T0)), [1])
        self.assertEqual(self.ids(e.evaluate({"co2": 1000}, now=T0 + 5)), [])  # 按阈值复位
        self.assertEqual(self.ids(e.evaluate({"co2": 1001}, now=T0 + 10)), [1])


class TestRuleEngineDurationGrace(EngineCase):
    def duration_rule(self, **kw):
        return rule(rid=5, metric="occupancy", operator="==", value=0,
                    duration_s=600, **kw)

    def test_duration_not_before_and_exactly_at(self):
        e = self.make_engine([self.duration_rule()])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0)), [])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 599)), [])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 600)), [5])

    def test_duration_break_resets_timer_without_grace(self):
        e = self.make_engine([self.duration_rule()])
        e.evaluate({"occupancy": 0}, now=T0)
        e.evaluate({"occupancy": 3}, now=T0 + 300)          # 打断
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 400)), [])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 999)), [])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 1000)), [5])

    def test_duration_time_scale(self):
        e = self.make_engine([self.duration_rule()], time_scale=60)
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0)), [])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 9)), [])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 10)), [5])

    def test_grace_within_tolerance_keeps_timer(self):
        e = self.make_engine([self.duration_rule(grace_ticks=2)], time_scale=60)
        e.evaluate({"occupancy": 0}, now=T0)
        e.evaluate({"occupancy": 0}, now=T0 + 5)
        self.assertEqual(self.ids(e.evaluate({"occupancy": 1}, now=T0 + 6)), [])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 1}, now=T0 + 7)), [])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 10)), [5])

    def test_grace_exceeded_resets_timer(self):
        e = self.make_engine([self.duration_rule(grace_ticks=2)], time_scale=60)
        e.evaluate({"occupancy": 0}, now=T0)
        for i in (1, 2, 3):
            e.evaluate({"occupancy": 1}, now=T0 + i)
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 4)), [])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 13)), [])
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 14)), [5])

    def test_grace_miss_counter_resets_after_met(self):
        e = self.make_engine([self.duration_rule(grace_ticks=1)], time_scale=60)
        e.evaluate({"occupancy": 0}, now=T0)
        e.evaluate({"occupancy": 1}, now=T0 + 2)   # miss 1（容错内）
        e.evaluate({"occupancy": 0}, now=T0 + 4)   # 满足，miss 计数清零
        e.evaluate({"occupancy": 1}, now=T0 + 6)   # 又 miss 1（仍容错内）
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 10)), [5])


class TestRuleEngineReload(EngineCase):
    def test_reload_keeps_triggered_state(self):
        e = self.make_engine([rule()])
        self.assertEqual(self.ids(e.evaluate({"co2": 1100}, now=T0)), [1])
        e.reload()
        self.assertEqual(self.ids(e.evaluate({"co2": 1200}, now=T0 + 5)), [])

    def test_reload_new_threshold_applies(self):
        e = self.make_engine([rule()])
        self.rewrite_rules([rule(value=2000)])
        e.reload()
        self.assertEqual(self.ids(e.evaluate({"co2": 1500}, now=T0)), [])
        self.assertEqual(self.ids(e.evaluate({"co2": 2001}, now=T0 + 5)), [1])

    def test_reload_removed_rule_state_dropped(self):
        e = self.make_engine([rule()])
        self.assertEqual(self.ids(e.evaluate({"co2": 1100}, now=T0)), [1])
        self.rewrite_rules([])
        e.reload()
        self.assertEqual(self.ids(e.evaluate({"co2": 1100}, now=T0 + 5)), [])
        self.rewrite_rules([rule()])
        e.reload()
        self.assertEqual(self.ids(e.evaluate({"co2": 1100}, now=T0 + 10)), [1])

    def test_reload_keeps_duration_timer(self):
        r = rule(rid=5, metric="occupancy", operator="==", value=0, duration_s=600)
        e = self.make_engine([r], time_scale=60)
        e.evaluate({"occupancy": 0}, now=T0)
        e.reload()
        self.assertEqual(self.ids(e.evaluate({"occupancy": 0}, now=T0 + 10)), [5])


class TestLocalStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "buffer.db")
        self.store = LocalStore(self.db)
        self.addCleanup(self.store.close)

    def test_buffer_pending_order_and_limit(self):
        for i in range(5):
            self.store.buffer_reading({"ts": f"t{i}", "co2": 700 + i})
        self.assertEqual(self.store.pending_count(), 5)
        rows = self.store.pending_readings(limit=3)
        self.assertEqual([p["co2"] for _, p in rows], [700, 701, 702])

    def test_mark_replayed_deletes_only_marked(self):
        ids = [self.store.buffer_reading({"ts": "t", "co2": i}) for i in range(4)]
        self.store.mark_replayed(ids[:2])
        self.assertEqual(self.store.pending_count(), 2)
        self.assertEqual([p["co2"] for _, p in self.store.pending_readings()], [2, 3])
        self.store.mark_replayed([])          # 空列表 no-op
        self.store.mark_replayed([99999])     # 不存在 id no-op
        self.assertEqual(self.store.pending_count(), 2)

    def test_alarm_buffer_separate_from_readings(self):
        self.store.buffer_reading({"ts": "t", "co2": 1})
        aid = self.store.buffer_alarm({"ts": "t", "type": "smoke", "message": "烟雾"})
        self.assertEqual(self.store.pending_alarm_count(), 1)
        self.assertEqual(self.store.pending_alarms()[0][1]["message"], "烟雾")
        self.store.mark_alarms_replayed([aid])
        self.assertEqual(self.store.pending_alarm_count(), 0)
        self.assertEqual(self.store.pending_count(), 1)  # 读数缓冲不受影响

    def test_control_log_roundtrip_and_order(self):
        self.store.log_control("t1", "rule", 1, "fresh_air", "on", True, "ok")
        self.store.log_control("t2", "manual", None, "light", "off", False, "fail")
        self.assertEqual(self.store.control_log_count(), 2)
        recent = self.store.recent_control_log(limit=1)
        self.assertEqual(recent[0]["device"], "light")
        self.assertEqual(recent[0]["success"], 0)
        self.assertEqual(self.store.recent_control_log()[1]["success"], 1)

    def test_unicode_and_missing_ts(self):
        self.store.buffer_reading({"note": "教室无人"})
        self.assertEqual(self.store.pending_readings()[0][1]["note"], "教室无人")

    def test_persistence_across_reopen(self):
        self.store.buffer_reading({"ts": "t", "co2": 42})
        self.store.close()
        reopened = LocalStore(self.db)
        try:
            self.assertEqual(reopened.pending_count(), 1)
        finally:
            reopened.close()
        self.store = LocalStore(self.db)  # 供 cleanup 关闭

    def test_concurrent_writers(self):
        def write(n):
            for i in range(25):
                self.store.buffer_reading({"ts": "t", "co2": n * 100 + i})
        threads = [threading.Thread(target=write, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(self.store.pending_count(), 100)


class TestPreScheduler(unittest.TestCase):
    CLASSES = [{"date": "2026-12-02", "start": "08:00", "end": "09:40",
                "course": "编译原理"}]

    def test_window_inclusive_start_exclusive_class_start(self):
        prepared = set()
        self.assertEqual(check_due(self.CLASSES, datetime(2026, 12, 2, 7, 39),
                                   20, prepared), [])
        due = check_due(self.CLASSES, datetime(2026, 12, 2, 7, 40), 20, prepared)
        self.assertEqual(len(due), 1)  # start-prep 边界含
        self.assertEqual(check_due(self.CLASSES, datetime(2026, 12, 2, 7, 50),
                                   20, prepared), [])  # 已准备不重复

    def test_at_class_start_no_longer_due(self):
        self.assertEqual(check_due(self.CLASSES, datetime(2026, 12, 2, 8, 0),
                                   20, set()), [])

    def test_malformed_entries_skipped(self):
        classes = [{"date": "bad", "start": "08:00"}, {"start": "08:00"},
                   {"date": "2026-12-02", "start": "xx"}] + self.CLASSES
        due = check_due(classes, datetime(2026, 12, 2, 7, 45), 20, set())
        self.assertEqual([c["course"] for c in due], ["编译原理"])

    def test_load_schedule_dict_and_list(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"classes": self.CLASSES}, f)
            self.assertEqual(load_schedule(p), self.CLASSES)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(self.CLASSES, f)
            self.assertEqual(load_schedule(p), self.CLASSES)

    def test_prep_minutes_env(self):
        old = os.environ.get("PREP_DEMO_MINUTES")
        try:
            os.environ.pop("PREP_DEMO_MINUTES", None)
            self.assertEqual(prep_minutes(), 20)
            os.environ["PREP_DEMO_MINUTES"] = "1"
            self.assertEqual(prep_minutes(), 1)
            os.environ["PREP_DEMO_MINUTES"] = "abc"
            self.assertEqual(prep_minutes(), 20)
        finally:
            if old is None:
                os.environ.pop("PREP_DEMO_MINUTES", None)
            else:
                os.environ["PREP_DEMO_MINUTES"] = old

    def test_prep_actions_content(self):
        self.assertEqual([a["device"] for a in PREP_ACTIONS],
                         ["projector", "light", "ac", "fresh_air"])
        ac = [a for a in PREP_ACTIONS if a["device"] == "ac"][0]
        self.assertEqual(ac["params"]["temperature"], 24)


class TestSelfCheck(unittest.TestCase):
    def full_states(self):
        return {a: {"state": "off"} for a in ACTUATORS}

    def test_all_ok(self):
        r = run_self_check(True, now_beijing(), 6, self.full_states())
        self.assertTrue(r["ok"])
        self.assertEqual(r["issues"], [])
        self.assertTrue(all(r["items"].values()))

    def test_each_failure_reported(self):
        stale = now_beijing() - timedelta(seconds=11)
        r = run_self_check(False, stale, 0, {})
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["issues"]), 4)
        self.assertFalse(any(r["items"].values()))

    def test_sensor_stream_freshness_boundary(self):
        fresh = now_beijing() - timedelta(seconds=9)
        self.assertTrue(run_self_check(True, fresh, 1,
                                       self.full_states())["items"]["sensor_stream"])
        self.assertFalse(run_self_check(True, None, 1,
                                        self.full_states())["items"]["sensor_stream"])

    def test_missing_one_actuator_named(self):
        states = self.full_states()
        del states["curtain"]
        r = run_self_check(True, now_beijing(), 1, states)
        self.assertFalse(r["ok"])
        self.assertIn("curtain", r["issues"][0])
        r2 = run_self_check(True, now_beijing(), 1, None)
        self.assertFalse(r2["items"]["actuators_ready"])

    def test_negative_rules_count_should_not_be_ok(self):
        # 缺陷：rules_count<0 时 items.rules_loaded=False 但 issues 为空、ok=True，自相矛盾。
        r = run_self_check(True, now_beijing(), -1, self.full_states())
        self.assertFalse(r["ok"])


class TestFocusSim(unittest.TestCase):
    """系数 0.03（报告口径）：score = max(0.60, 1.0 - 0.03*changes)。"""

    def feed(self, values):
        sim = FocusSim()
        event = None
        for v in values:
            event = sim.tick(v, ts="2026-12-02T08:00:00")
        return event

    def test_window_not_full_returns_none(self):
        sim = FocusSim()
        for _ in range(WINDOW - 1):
            self.assertIsNone(sim.tick(30))
        self.assertIsNotNone(sim.tick(30))

    def test_stable_occupancy_score_1(self):
        event = self.feed([30] * WINDOW)
        self.assertEqual(event["changes"], 0)
        self.assertEqual(event["focus_score"], 1.0)
        self.assertEqual(event["basis"], "occupancy_stability")
        self.assertEqual(event["ts"], "2026-12-02T08:00:00")

    def test_coefficient_003_per_change(self):
        # 1 次变化 -> 0.97；5 次变化 -> 0.85
        self.assertEqual(self.feed([30] * 11 + [29])["focus_score"], 0.97)
        values = [30, 29, 30, 29, 30, 29] + [29] * 6
        event = self.feed(values)
        self.assertEqual(event["changes"], 5)
        self.assertEqual(event["focus_score"], 0.85)

    def test_max_changes_score_067_floor_unreachable(self):
        # 交替变化 11 次（窗口内上限）：1-0.03*11=0.67，0.60 下限实际够不到。
        event = self.feed([30, 29] * 6)
        self.assertEqual(event["changes"], 11)
        self.assertEqual(event["focus_score"], 0.67)

    def test_window_clears_after_emit(self):
        sim = FocusSim()
        for _ in range(WINDOW):
            sim.tick(30)
        for _ in range(WINDOW - 1):
            self.assertIsNone(sim.tick(20))
        event = sim.tick(20)
        self.assertEqual(event["focus_score"], 1.0)


class _FakeRng:
    def __init__(self, rand):
        self._rand = rand

    def choice(self, seq):
        return seq[0]

    def uniform(self, a, b):
        return (a + b) / 2

    def random(self):
        return self._rand


class _FakeMqtt:
    def __init__(self):
        self.published = []

    def publish(self, topic, event):
        self.published.append((topic, event))
        return True


class TestFaceMatch(unittest.TestCase):
    def test_make_event_fields_and_ranges(self):
        rng = random.Random(42)
        for _ in range(200):
            e = make_event(rng)
            self.assertIn(e["student_label"], SAMPLES)
            self.assertTrue(0.85 <= e["confidence"] <= 0.98)
            self.assertIn(e["result"], ("matched", "failed"))

    def test_make_event_failed_branch(self):
        self.assertEqual(make_event(_FakeRng(0.01))["result"], "failed")
        self.assertEqual(make_event(_FakeRng(0.50))["result"], "matched")

    def test_simulator_window_and_throttle(self):
        mqtt = _FakeMqtt()
        classes = [{"date": "2026-12-02", "start": "08:00", "course": "编译原理"}]
        sim = AttendanceSimulator(mqtt, classes)
        self.assertIsNone(sim.tick(datetime(2026, 12, 2, 7, 59)))       # 未开始
        self.assertIsNotNone(sim.tick(datetime(2026, 12, 2, 8, 0)))     # 窗口内首发
        self.assertIsNone(sim.tick(datetime(2026, 12, 2, 8, 0, 20)))    # 30 秒节流
        self.assertIsNotNone(sim.tick(datetime(2026, 12, 2, 8, 0, 30)))  # 满 30 秒再发
        self.assertIsNone(sim.tick(datetime(2026, 12, 2, 8, 5)))        # 5 分钟窗口结束
        self.assertEqual(len(mqtt.published), 2)

    def test_simulator_malformed_class_skipped(self):
        sim = AttendanceSimulator(_FakeMqtt(), [{"date": "bad", "start": "08:00"}])
        self.assertIsNone(sim.tick(datetime(2026, 12, 2, 8, 0)))


class TestDeviceControl(unittest.TestCase):
    def test_on_off_set(self):
        dc = DeviceControl()
        ok, r = dc.execute("light", "on", {"brightness": 80})
        self.assertTrue(ok)
        self.assertEqual(r["state"], {"state": "on", "brightness": 80})
        ok, r = dc.execute("ac", "set", {"mode": "cool", "temperature": 24})
        self.assertTrue(ok)
        self.assertEqual(dc.get("ac")["state"], "on")  # set 同时开机
        dc.execute("light", "off")
        self.assertEqual(dc.get("light")["state"], "off")

    def test_unknown_device_and_action(self):
        dc = DeviceControl()
        ok, r = dc.execute("nope", "on")
        self.assertFalse(ok)
        self.assertIn("error", r)
        ok, _ = dc.execute("light", "explode")
        self.assertFalse(ok)
        self.assertEqual(dc.get("light")["state"], "off")  # 状态未被改动
        self.assertIsNone(dc.get("nope"))

    def test_snapshot_is_deepcopy(self):
        dc = DeviceControl()
        snap = dc.snapshot()
        snap["light"]["state"] = "on"
        self.assertEqual(dc.get("light")["state"], "off")


class TestSensorSim(unittest.TestCase):
    def test_reading_fields_and_ranges(self):
        sim = SensorSim(scenario="normal", seed=7)
        for _ in range(50):
            r = sim.next_reading(now=datetime(2026, 12, 2, 8, 30))
            self.assertEqual(r["room"], "101")
            self.assertTrue(16 <= r["temperature"] <= 32)
            self.assertTrue(30 <= r["humidity"] <= 65)
            self.assertGreaterEqual(r["co2"], 400)
            self.assertFalse(r["smoke"])
            self.assertFalse(r["replayed"])

    def test_empty_scenario_zero_occupancy(self):
        sim = SensorSim(scenario="empty", seed=1)
        for _ in range(10):
            self.assertEqual(sim.next_reading(
                now=datetime(2026, 12, 2, 8, 30))["occupancy"], 0)

    def test_smoke_scenario_window(self):
        sim = SensorSim(scenario="smoke", seed=1)
        readings = [sim.next_reading(now=datetime(2026, 12, 2, 8, 30))
                    for _ in range(8)]  # elapsed 5..40 秒
        self.assertFalse(readings[0]["smoke"])   # 5s
        self.assertTrue(readings[3]["smoke"])    # 20s 在 15~35 窗口内
        self.assertFalse(readings[7]["smoke"])   # 40s 已过窗口

    def test_seeded_determinism(self):
        a = SensorSim(scenario="normal", seed=3)
        b = SensorSim(scenario="normal", seed=3)
        now = datetime(2026, 12, 2, 8, 30)
        self.assertEqual([a.next_reading(now=now) for _ in range(5)],
                         [b.next_reading(now=now) for _ in range(5)])

    def test_fresh_air_on_co2_declines_below_threshold(self):
        sim = SensorSim(scenario="normal", seed=7)
        sim.co2 = 1522.0; sim.occupancy = 33
        devices = {"fresh_air": {"state": "on"}}
        vals = [sim.next_reading(now=datetime(2026, 12, 10, 16, 30) + timedelta(seconds=5*i), devices=devices)["co2"] for i in range(37)]
        self.assertLess(vals[12], vals[0])
        self.assertLess(vals[24], vals[12])
        self.assertLess(vals[-1], 1000)
        self.assertGreater(vals[1], 1400)  # 渐进下降，不瞬间跳变

    def test_fresh_air_off_co2_rises_with_occupancy(self):
        sim = SensorSim(scenario="normal", seed=7)
        sim.co2 = 800.0; sim.occupancy = 33
        devices = {"fresh_air": {"state": "off"}}
        vals = [sim.next_reading(now=datetime(2026, 12, 10, 16, 30) + timedelta(seconds=5*i), devices=devices)["co2"] for i in range(49)]
        self.assertGreater(vals[12], vals[0])
        self.assertGreater(vals[-1], 1100)

    def test_rule_trigger_closes_co2_loop(self):
        sim = SensorSim(scenario="normal", seed=11)
        sim.co2 = 1250.0; sim.occupancy = 30
        devices = DeviceControl()
        engine = EngineCase.make_engine(self, [rule(hysteresis=50)])
        fired = False
        vals = []
        for i in range(49):
            reading = sim.next_reading(now=datetime(2026, 12, 10, 16, 30) + timedelta(seconds=5*i), devices=devices.snapshot())
            vals.append(reading["co2"])
            for event in engine.evaluate(reading, now=T0 + i*5):
                fired = True
                for action in event["actions"]:
                    devices.execute(action["device"], action["action"], action.get("params"))
        self.assertTrue(fired)
        self.assertEqual(devices.get("fresh_air")["state"], "on")
        self.assertLess(vals[-1], 1000)

    def test_light_and_ac_actuator_feedback(self):
        sim = SensorSim(scenario="light-low", seed=5)
        sim.temperature = 28.0; sim.light = 200.0
        devices = {"light": {"state": "on", "brightness": 100}, "ac": {"state": "on", "temperature": 24, "mode": "cool"}}
        readings = [sim.next_reading(now=datetime(2026, 12, 10, 16, 30) + timedelta(seconds=5*i), devices=devices) for i in range(25)]
        self.assertGreater(readings[-1]["light"], 450)
        self.assertLess(readings[-1]["temperature"], 27.0)


class TestSensorOverride(EngineCase):
    def test_override_exact_next_frame_then_evolves(self):
        sim = SensorSim(scenario="normal", seed=7)
        sim.apply_override("co2", 1200)
        sim.apply_override("light", 200)
        sim.apply_override("temperature", 30)
        sim.apply_override("humidity", 80)
        now = datetime(2026, 12, 10, 18, 30)
        first = sim.next_reading(now=now, devices={})
        self.assertEqual((first["co2"], first["light"], first["temperature"], first["humidity"]),
                         (1200, 200, 30.0, 80.0))
        second = sim.next_reading(now=now + timedelta(seconds=5), devices={
            "fresh_air": {"state": "on"}, "light": {"state": "on", "brightness": 100},
            "ac": {"state": "on", "temperature": 24}})
        self.assertLess(second["co2"], 1200)
        self.assertGreater(second["light"], 200)
        self.assertLess(second["temperature"], 30.0)

    def test_override_validation_rejects_illegal_values(self):
        sim = SensorSim(scenario="normal", seed=1)
        for metric, value in [("temperature", 99), ("humidity", -1),
                              ("light", "dark"), ("co2", True),
                              ("occupancy", 1.5), ("occupancy", 61),
                              ("smoke", "yes"), ("unknown", 1)]:
            with self.subTest(metric=metric, value=value):
                with self.assertRaises(ValueError):
                    sim.apply_override(metric, value)

    def test_occupancy_smoke_hold_and_reset_auto(self):
        sim = SensorSim(scenario="normal", seed=2)
        sim.apply_override("occupancy", 0)
        sim.apply_override("smoke", True)
        now = datetime(2026, 12, 10, 18, 30)
        for i in range(3):
            r = sim.next_reading(now=now + timedelta(seconds=5*i))
            self.assertEqual(r["occupancy"], 0)
            self.assertTrue(r["smoke"])
        sim.reset_override()
        r = sim.next_reading(now=now + timedelta(seconds=20))
        self.assertFalse(r["smoke"])

    def test_override_co2_light_temperature_trigger_closed_loop(self):
        cases = [
            ("co2", 1200, rule(rid=1, metric="co2", operator=">", value=1000), "fresh_air"),
            ("light", 200, rule(rid=2, metric="light", operator="<", value=300,
                                actions=[{"device": "light", "action": "on", "params": {}}]), "light"),
            ("temperature", 30, rule(rid=3, metric="temperature", operator=">", value=26,
                                     actions=[{"device": "ac", "action": "set",
                                               "params": {"temperature": 24}}]), "ac"),
        ]
        for metric, value, r, device in cases:
            with self.subTest(metric=metric):
                sim = SensorSim(scenario="normal", seed=3)
                devices = DeviceControl()
                engine = self.make_engine([r])
                # 先触发一次并保持在迟滞带内，手动设定应允许下一帧重新评估
                engine.evaluate({metric: value}, now=T0)
                sim.apply_override(metric, value)
                engine.reset_for_metric(metric)
                reading = sim.next_reading(
                    now=datetime(2026, 12, 10, 18, 30), devices=devices.snapshot())
                self.assertEqual(reading[metric], value)
                events = engine.evaluate(reading, now=T0 + 5)
                self.assertEqual(self.ids(events), [r["id"]])
                for event in events:
                    for action in event["actions"]:
                        devices.execute(action["device"], action["action"],
                                        action.get("params"))
                self.assertEqual(devices.get(device)["state"], "on")


if __name__ == "__main__":
    unittest.main(verbosity=2)
