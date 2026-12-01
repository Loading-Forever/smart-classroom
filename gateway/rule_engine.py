"""规则引擎：读 rules.json，每条传感器数据评估全部启用规则。

- 条件多条之间为 AND；duration_s 条件的计时从条件首次持续满足开始算。
  演示加速：环境变量 RULE_TIME_SCALE（默认 1），如设为 60 则
  duration_s=600 的规则只需持续 10 秒即触发（1 秒算 60 秒），
  日志里会写明这是演示加速；默认不加速。
- 上升沿触发：条件满足 -> 执行 -> 记录“已触发”；条件解除后复位，
  下次满足可再触发，避免告警刷屏。
- 触发后由调用方（main.py）经 device_control 执行动作、写 control_log、
  发布 control/result；规则带 alarm 字段时再发布 alarm。
本模块本身不依赖 MQTT，便于单测。
"""
import json
import logging
import os
import time

log = logging.getLogger("gateway.rules")

OPERATORS = {
    ">": lambda a, b: a > b,
    "<": lambda a, b: a < b,
    ">=": lambda a, b: a >= b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}

# 平台下发的 rule/config 里规则对象没有 alarm 字段（CONTRACT 第 3 节
# 的规则结构本身也不含 alarm），按规则 id 补默认告警映射，保证平台
# 覆盖 rules.json 后 R1/R5/R6 仍能发出告警；规则自带 alarm 字段时优先用自带的。
DEFAULT_ALARMS = {
    1: {"level": "warning", "type": "co2_high",
        "message": "CO2 浓度 {value}ppm 超过 1000ppm 阈值"},
    5: {"level": "info", "type": "empty",
        "message": "教室无人持续10分钟，已关闭灯光与空调"},
    6: {"level": "critical", "type": "smoke",
        "message": "教室 101 检测到烟雾，请立即处理"},
}


def _eval_condition(reading, cond):
    metric = cond["metric"]
    if metric not in reading:
        return False
    value = reading[metric]
    op = cond["operator"]
    target = cond["value"]
    # 烟雾等布尔量：JSON 里 true/false，规则里写 true/false
    if isinstance(value, bool) or isinstance(target, bool):
        value, target = bool(value), bool(target)
    fn = OPERATORS.get(op)
    if fn is None:
        log.warning("未知比较符 %s", op)
        return False
    try:
        return bool(fn(value, target))
    except TypeError:
        return False


class RuleEngine:
    def __init__(self, rules_path, time_scale=None):
        self.rules_path = rules_path
        if time_scale is None:
            try:
                time_scale = float(os.environ.get("RULE_TIME_SCALE", "1"))
            except ValueError:
                time_scale = 1.0
        self.time_scale = time_scale if time_scale > 0 else 1.0
        if self.time_scale != 1.0:
            log.warning("RULE_TIME_SCALE=%s 演示加速生效：duration_s 按 1 秒算 %s 秒",
                        self.time_scale, self.time_scale)
        self.rules = []
        self._satisfied_since = {}  # rule_id -> 条件首次持续满足的 monotonic 时间
        self._triggered = set()     # 已触发（上升沿）尚未复位的 rule_id
        self.load()

    def load(self):
        # 热重载保留仍在新规则集里的 rule_id 的计时/已触发状态：
        # 平台每次改规则都会下发全量 rule/config，若每次都清空状态，
        # 已触发的规则会在重载后重复触发（Gemini second-opinion 指出）。
        # 规则本身被改动/删除时，对应状态按条件重评自然复位。
        old_since = getattr(self, "_satisfied_since", {})
        old_triggered = getattr(self, "_triggered", set())
        with open(self.rules_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        rules = data["rules"] if isinstance(data, dict) else data
        self.rules = rules
        new_ids = {r.get("id") for r in self.rules}
        self._satisfied_since = {k: v for k, v in old_since.items() if k in new_ids}
        self._triggered = {k for k in old_triggered if k in new_ids}
        log.info("已加载 %d 条规则（来自 %s）", len(self.rules), self.rules_path)
        return self.rules

    def reload(self):
        return self.load()

    def evaluate(self, reading, now=None):
        """评估一条传感器数据，返回触发事件列表。

        每项：{"rule": rule, "actions": [...], "alarm": {...}|None, "value": ...}
        now 为 time.monotonic()，便于测试注入。
        """
        now = time.monotonic() if now is None else now
        fired = []
        for rule in self.rules:
            if not rule.get("enabled", True):
                continue
            rid = rule.get("id")
            conditions = rule.get("conditions", [])
            met = all(_eval_condition(reading, c) for c in conditions)
            if not met:
                # 条件解除：复位计时与已触发标记
                self._satisfied_since.pop(rid, None)
                self._triggered.discard(rid)
                continue
            if rid not in self._satisfied_since:
                self._satisfied_since[rid] = now
            duration_s = rule.get("duration_s")
            if duration_s:
                effective = duration_s / self.time_scale
                if now - self._satisfied_since[rid] < effective:
                    continue  # 持续时间未到
            if rid in self._triggered:
                continue  # 已触发过，等条件解除复位后再触发
            self._triggered.add(rid)
            alarm = rule.get("alarm") or DEFAULT_ALARMS.get(rid)
            value = None
            if conditions:
                value = reading.get(conditions[0]["metric"])
            fired.append({"rule": rule, "actions": rule.get("actions", []),
                          "alarm": alarm, "value": value})
            log.info("规则触发 R%s %s（value=%s）", rid, rule.get("name"), value)
        return fired

    @staticmethod
    def format_alarm(alarm, value):
        """按 CONTRACT 第 1 节格式生成告警消息。"""
        if not alarm:
            return None
        template = alarm.get("message", "")
        try:
            message = template.format(value=value)
        except Exception:
            message = template
        return {"level": alarm.get("level", "warning"),
                "type": alarm.get("type", ""),
                "message": message,
                "value": value}
