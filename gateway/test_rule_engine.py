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


def reading(co2=800, light=500, occupancy=3, smoke=False, temperature=22.0):
    return {"room": "101", "ts": "2026-12-01T00:00:00", "temperature": temperature,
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


# ---- 复位动作（when="reset"）：命中开、回落关 ----
RULES_RESET = {"rules": [
    {"id": 1, "name": "CO2超标开新风", "enabled": True, "level": "warning",
     "conditions": [{"metric": "co2", "operator": ">", "value": 1000, "hysteresis": 50}],
     "actions": [{"device": "fresh_air", "action": "on", "params": {}},
                 {"device": "fresh_air", "action": "off", "params": {}, "when": "reset"}],
     "duration_s": None},
    {"id": 7, "name": "老规则无复位动作", "enabled": True, "level": "info",
     "conditions": [{"metric": "light", "operator": "<", "value": 300, "hysteresis": 50}],
     "actions": [{"device": "light", "action": "on", "params": {}}],
     "duration_s": None},
    {"id": 8, "name": "规则级reset_actions写法", "enabled": True, "level": "info",
     "conditions": [{"metric": "temperature", "operator": ">", "value": 26, "hysteresis": 1}],
     "actions": [{"device": "ac", "action": "set", "params": {"mode": "cool"}}],
     "reset_actions": [{"device": "ac", "action": "off", "params": {}}],
     "duration_s": None},
]}


def make_engine_of(rules):
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
    json.dump(rules, f, ensure_ascii=False)
    f.close()
    return RuleEngine(f.name, time_scale=1)


def test_reset_actions():
    e = make_engine_of(RULES_RESET)
    ev = e.evaluate(reading(co2=1008), now=T0)
    assert len(ev) == 1 and ev[0]["kind"] == "trigger", "1008 应触发一次"
    assert [a["device"] for a in ev[0]["actions"]] == ["fresh_air"], "触发只执行开新风"
    assert all("when" not in a for a in ev[0]["actions"]), "触发事件不应夹带复位动作"

    assert e.evaluate(reading(co2=980), now=T0 + 5) == [], "980 在保持带内，不触发也不复位"
    assert e.evaluate(reading(co2=1010), now=T0 + 10) == [], "保持带内回升不重复触发"

    ev = e.evaluate(reading(co2=940), now=T0 + 15)
    assert len(ev) == 1 and ev[0]["kind"] == "reset", "940 应复位并下发关新风"
    assert ev[0]["actions"] == [{"device": "fresh_air", "action": "off", "params": {}}], "复位动作应为关新风"
    assert ev[0]["alarm"] is None, "复位不发告警"

    ev = e.evaluate(reading(co2=1010), now=T0 + 20)
    assert len(ev) == 1 and ev[0]["kind"] == "trigger", "复位后再次超标应重新开新风"
    print("PASS reset actions (>1000 开 / <=950 关 / 可再次触发)")


def test_rule_level_reset_actions():
    e = make_engine_of(RULES_RESET)
    assert [x["kind"] for x in e.evaluate(reading(temperature=27), now=T0)] == ["trigger"]
    ev = e.evaluate(reading(temperature=25), now=T0 + 5)
    assert len(ev) == 1 and ev[0]["kind"] == "reset", "温度回落到 <=25 应复位"
    assert ev[0]["actions"] == [{"device": "ac", "action": "off", "params": {}}], "规则级 reset_actions 应生效"
    print("PASS rule-level reset_actions")


def test_no_reset_action_keeps_behavior():
    e = make_engine_of(RULES_RESET)
    assert [x["kind"] for x in e.evaluate(reading(light=250), now=T0)] == ["trigger"]
    assert e.evaluate(reading(light=400), now=T0 + 5) == [], "没有复位动作的规则复位时不产生事件"
    assert [x["kind"] for x in e.evaluate(reading(light=200), now=T0 + 10)] == ["trigger"], "复位后可再次触发"
    print("PASS 无复位动作的规则行为不变")


def test_snapshot_reading_is_immediate_and_side_effect_free():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "gateway"))
    from sensor_sim import SensorSim
    sim = SensorSim(seed=7)
    sim.apply_override("co2", 1200)
    before = sim.elapsed_s
    snap = sim.snapshot_reading()
    assert abs(sim.elapsed_s - before) < 1e-9, "快照不得推进模拟时间"
    assert snap["co2"] == 1200, "快照应立刻反映手动设定值"
    assert set(snap) == {"room", "ts", "temperature", "humidity", "light",
                         "co2", "occupancy", "smoke", "replayed"}, "字段应与 next_reading 一致"
    e = make_engine_of(RULES_RESET)
    ev = e.evaluate(snap, now=T0)
    assert len(ev) == 1 and ev[0]["kind"] == "trigger", "设定值应能当场触发规则（不必等下一帧）"
    print("PASS snapshot_reading 立即生效且不改模拟状态")


def test_manual_override_triggers_open_then_close():
    """演示调节链路：设高→开，设低→关（复位动作），保持带内→不动。"""
    e = make_engine_of(RULES_RESET)

    # 1) 现场 CO2 超标：开新风
    assert [x["kind"] for x in e.evaluate(reading(co2=1050), now=T0)] == ["trigger"]

    # 2) 手动把 CO2 调到 1200：仍然应该“开”（重新触发，保持开）
    snap = reading(co2=1200)
    e.reset_for_metric("co2", reading=snap)
    ev = e.evaluate(snap, now=T0 + 5)
    assert [x["kind"] for x in ev] == ["trigger"], "手动调高应重新触发开新风"

    # 3) 手动把 CO2 调到 900：应立刻走复位、关新风
    snap = reading(co2=900)
    e.reset_for_metric("co2", reading=snap)
    ev = e.evaluate(snap, now=T0 + 10)
    assert [x["kind"] for x in ev] == ["reset"], "手动调低到 900 应触发复位动作"
    assert ev[0]["actions"] == [{"device": "fresh_air", "action": "off", "params": {}}]

    # 4) 手动调到 980（迟滞保持带内）：不应有任何动作
    snap = reading(co2=980)
    e.reset_for_metric("co2", reading=snap)
    assert e.evaluate(snap, now=T0 + 15) == [], "保持带内不应开关执行器"

    # 5) 再次调到 1010：重新开
    snap = reading(co2=1010)
    e.reset_for_metric("co2", reading=snap)
    assert [x["kind"] for x in e.evaluate(snap, now=T0 + 20)] == ["trigger"]
    print("PASS 演示调节链路（调高开 / 调低关 / 保持带内不动 / 再调高再开）")


if __name__ == "__main__":
    test_hysteresis_r1()
    test_hysteresis_r2()
    test_grace_r5()
    test_duration_uses_data_ts()
    test_reload_keeps_triggered()
    test_reset_actions()
    test_rule_level_reset_actions()
    test_no_reset_action_keeps_behavior()
    test_snapshot_reading_is_immediate_and_side_effect_free()
    test_manual_override_triggers_open_then_close()
    print("ALL RULE ENGINE TESTS PASSED")
