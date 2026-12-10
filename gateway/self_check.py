"""课前自动设备自检（UC10）。

在课前准备动作执行前运行，四项检查：
  1. mqtt_connected：网关与 broker 的连接是否正常
  2. sensor_stream：最近一条传感器读数是否在 10 秒内
  3. rules_loaded：规则是否已加载（条数大于 0）
  4. actuators_ready：5 个执行器（灯光/空调/新风/投影/幕布）状态是否可读
返回 {"ok": bool, "items": {...}, "issues": [...]}；有问题时 issues 列出原因。
自检通过与否都不影响准备动作的本地执行（准备不依赖 broker）；
有问题时主循环经告警主题上报一条 warning 告警。
"""
from datetime import timedelta

try:
    from .beijing_time import now_beijing
except ImportError:  # 直接 python gateway/self_check.py 运行时
    from beijing_time import now_beijing

ACTUATORS = ["light", "ac", "fresh_air", "projector", "curtain"]


def run_self_check(mqtt_connected, last_reading_at, rules_count, actuator_states):
    issues = []
    items = {
        "mqtt_connected": bool(mqtt_connected),
        "sensor_stream": False,
        "rules_loaded": rules_count > 0,
        "actuators_ready": False,
    }
    if not mqtt_connected:
        issues.append("MQTT 未连接")
    if last_reading_at is None or now_beijing() - last_reading_at > timedelta(seconds=10):
        issues.append("传感器数据流中断（最近读数超过 10 秒）")
    else:
        items["sensor_stream"] = True
    if rules_count <= 0:
        issues.append("规则未加载")
    missing = [a for a in ACTUATORS if a not in (actuator_states or {})]
    if missing:
        issues.append("执行器状态不可读：" + "、".join(missing))
    else:
        items["actuators_ready"] = True
    return {"ok": not issues, "items": items, "issues": issues}
