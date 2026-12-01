"""规则引擎回归测试（标准库 only，无需 pytest）。

用法：python3 gateway/test_rule_engine.py
覆盖：迟滞复位带、容错 grace_ticks、duration 用数据时间戳计时、
上升沿不重复触发、热重载保留已触发状态。
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rule_engine import RuleEngine

RULES = {"rules": [
    {"id": 1, "name": "CO2超标开新风", "enabled": True, "level": "warning",
     "conditions": [{"metric": "co2", "operator": ">", "value": 1000, "hysteresis": 50}],
     "actions": [{"device": "fresh_air", "action": "on", "params": {}}], "duration_s": None},
    {"id": 2, "name": "光照不足开灯", "enabled": True, "level": "warning",
     "conditions": [{"metric": "light", "operator": "<", "value": 300, "hysteresis": 50}],
     "actions": [{"device": "light", "action": "on", "params": {}}], "duration_s": None},
    {"id": 5, "name": "无人10分钟关灯关空调", "enabled": True, "level": "info",
     "conditions": [{"metric": "occupancy", "operator": "==", "value": 0}],
     "actions": [{"device": "light", "action": "off", "params": {}},
                 {"device": "ac", "action": "off", "params": {}}],
     "duration_s": 600, "grace_ticks": 2},
]}

T0 = 1700000000.0


def make_engine():
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(RULES, f, ensure_ascii=False)
    f.close()
    return RuleEngine(f.name, time_scale=60)  # duration 600 秒加速为 10 秒


def reading(co2=800, light=500, occupancy=3, smoke=False):
    return {"room": "101", "ts": "2026-12-01T00:00:00", "temperature": 22.0,
            "humidity": 45.0, "light": light, "co2": co2,
            "occupancy": occupancy, "smoke": smoke}


def fired_ids(events):
    return [e["rule"]["id"] for e in events]


def test_hysteresis_r1():
    e = make_engine()
    assert fired_ids(e.evaluate(reading(co2=1008), now=T0)) == [1], "R1 应在 1008 触发"
    assert fired_ids(e.evaluate(reading(co2=1100), now=T0 + 5)) == [], "持续超标不重复触发"
    assert fired_ids(e.evaluate(reading(co2=990), now=T0 + 10)) == [], "990 在保持带内，不复位"
    assert fired_ids(e.evaluate(reading(co2=1010), now=T0 + 15)) == [], "保持带内回升仍不重复触发"
    assert fired_ids(e.evaluate(reading(co2=940), now=T0 + 20)) == [], "940 离开保持带，复位（不触发）"
    assert fired_ids(e.evaluate(reading(co2=1010), now=T0 + 25)) == [1], "复位后再次超标应再触发"
    print("PASS hysteresis R1 (触发>1000 / 复位<=950)")


def test_hysteresis_r2():
    e = make_engine()
    assert fired_ids(e.evaluate(reading(light=229), now=T0)) == [2], "R2 应在 229 触发"
    assert fired_ids(e.evaluate(reading(light=320), now=T0 + 5)) == [], "320 在保持带内，不复位"
    assert fired_ids(e.evaluate(reading(light=360), now=T0 + 10)) == [], "360 离开保持带，复位"
    assert fired_ids(e.evaluate(reading(light=250), now=T0 + 15)) == [2], "复位后再次不足应再触发"
    print("PASS hysteresis R2 (触发<300 / 复位>=350)")


def test_grace_r5():
    e = make_engine()
    # t=0/5 满足；t=10/15 两次不满足（容错 2 条）；t=20 满足，累计已 20 秒 >= 10 秒加速阈值
    assert fired_ids(e.evaluate(reading(occupancy=0), now=T0)) == []
    assert fired_ids(e.evaluate(reading(occupancy=0), now=T0 + 5)) == []
    assert fired_ids(e.evaluate(reading(occupancy=1), now=T0 + 10)) == [], "第 1 次 miss 在容错内"
    assert fired_ids(e.evaluate(reading(occupancy=1), now=T0 + 15)) == [], "第 2 次 miss 在容错内"
    assert fired_ids(e.evaluate(reading(occupancy=0), now=T0 + 20)) == [5], "容错后应触发"
    print("PASS grace R5 (2 条容错内不归零)")

    e = make_engine()
    # 3 次连续不满足：超过容错，计时归零；之后重新计时
    e.evaluate(reading(occupancy=0), now=T0)
    e.evaluate(reading(occupancy=0), now=T0 + 5)
    e.evaluate(reading(occupancy=1), now=T0 + 10)
    e.evaluate(reading(occupancy=1), now=T0 + 15)
    assert fired_ids(e.evaluate(reading(occupancy=1), now=T0 + 20)) == [], "第 3 次 miss 应归零"
    assert fired_ids(e.evaluate(reading(occupancy=0), now=T0 + 25)) == [], "归零后重新计时"
    assert fired_ids(e.evaluate(reading(occupancy=0), now=T0 + 35)) == [5], "重新计时 10 秒后触发"
    print("PASS grace R5 (超过容错归零并重新计时)")


def test_duration_uses_data_ts():
    e = make_engine()
    # 两条读数的数据时间戳相隔 30 秒（模拟丢包后积压到达）：按数据时间算已满 10 秒加速阈值
    assert fired_ids(e.evaluate(reading(occupancy=0), now=T0)) == []
    assert fired_ids(e.evaluate(reading(occupancy=0), now=T0 + 30)) == [5], "应按数据时间戳计时"
    print("PASS duration uses data ts (30 秒数据间隔即触发)")


def test_reload_keeps_triggered():
    e = make_engine()
    assert fired_ids(e.evaluate(reading(co2=1008), now=T0)) == [1]
    e.reload()
    assert fired_ids(e.evaluate(reading(co2=1100), now=T0 + 5)) == [], "热重载后已触发规则不重复触发"
    print("PASS reload keeps triggered state")


if __name__ == "__main__":
    test_hysteresis_r1()
    test_hysteresis_r2()
    test_grace_r5()
    test_duration_uses_data_ts()
    test_reload_keeps_triggered()
    print("ALL RULE ENGINE TESTS PASSED")
