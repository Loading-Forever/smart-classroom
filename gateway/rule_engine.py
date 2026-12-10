"""规则引擎：读 rules.json，每条传感器数据评估全部启用规则。

- 条件多条之间为 AND；duration_s 条件的计时从条件首次持续满足开始算。
  演示加速：环境变量 RULE_TIME_SCALE（默认 1），如设为 60 则
  duration_s=600 的规则只需持续 10 秒即触发（1 秒算 60 秒），
  日志里会写明这是演示加速；默认不加速。
- 上升沿触发：条件满足 -> 执行 -> 记录“已触发”；条件解除后复位，
  下次满足可再触发，避免告警刷屏。
- 迟滞（hysteresis，写在条件里，单位与阈值相同）：已触发的规则只有
  当数值回到“复位阈值”另一侧才复位，可挡阈值边缘的毛刺。
  以 > 为例，阈值 1000、迟滞 50：数值 > 1000 触发，数值 <= 950 才复位；
  1000 与 950 之间是保持带，已触发保持触发、未触发保持未触发。
  < 与之对称（阈值 300、迟滞 50：< 300 触发，>= 350 复位）；
  == / != 是布尔或等值条件，无迟滞，复位口径与触发口径相同。
- 容错（grace_ticks，写在规则里，单位为连续不满足的读数条数）：
  持续计时中的规则允许连续 grace_ticks 条读数不满足而不归零计时，
  超过才归零。R5（无人 10 分钟）grace_ticks=2，即人数偶尔跳变 1~2 条
  读数（5~10 秒）不打断计时。
- duration 计时用数据自带时间戳（reading["ts"]，epoch 秒），不用网关
  处理时钟；接真实传感器丢包或积压时，持续时间判定仍按数据时间算。
- 触发后由调用方（main.py）经 device_control 执行动作、写 control_log、
  发布 control/result；规则带 alarm 字段时再发布 alarm。
- 复位动作（reset_actions）：规则离开迟滞带、状态复位时执行的动作，
  用来把执行器带回“安全/待机”状态。两种写法等价：
  (1) 规则级 reset_actions 列表；
  (2) 动作级 when="reset" 标记（写在 actions 里，便于平台用同一个字段下发）。
  例：CO2 规则 actions 里 [开新风, {关新风, when:reset}]，则 >1000 开、
  <=950 关。没有复位动作的规则行为不变（只触发、不复位执行）。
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


def _eval_condition(reading, cond, for_reset=False):
    """评估一条条件。for_reset=True 时按迟滞后的复位阈值评估：
    返回 True 表示“仍在保持带内（不复位）”，False 表示“已离开保持带（复位）”。
    无迟滞的条件复位口径与触发口径相同。
    """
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
    if for_reset:
        h = cond.get("hysteresis")
        if h is not None and not isinstance(value, bool) and not isinstance(target, bool):
            try:
                h = float(h)
            except (TypeError, ValueError):
                h = 0
            # 复位阈值：把触发阈值往“安全”方向挪一个迟滞量
            reset_target = {
                ">": target - h,
                ">=": target - h,
                "<": target + h,
                "<=": target + h,
            }.get(op)
            if reset_target is not None:
                try:
                    return bool(fn(value, reset_target))
                except TypeError:
                    return False
    try:
        return bool(fn(value, target))
    except TypeError:
        return False


def _split_actions(rule):
    """把一条规则的动作拆成（触发动作, 复位动作）。

    兼容两种复位写法：规则级 reset_actions，或动作级 when="reset"。
    没有 when 字段的动作一律视为触发动作（老规则行为不变）。
    """
    actions = rule.get("actions") or []
    trigger, reset = [], []
    for act in actions:
        if not isinstance(act, dict):
            trigger.append(act)
            continue
        if act.get("when") == "reset":
            reset.append({k: v for k, v in act.items() if k != "when"})
        else:
            trigger.append({k: v for k, v in act.items() if k != "when"} if "when" in act else act)
    for act in rule.get("reset_actions") or []:
        reset.append(act)
    return trigger, reset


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
        self._satisfied_since = {}  # rule_id -> 条件首次持续满足的数据时间戳（epoch 秒）
        self._triggered = set()     # 已触发（上升沿）尚未复位的 rule_id
        self._missed = {}           # rule_id -> 计时中连续不满足的读数条数（容错用）
        self.load()

    def load(self):
        # 热重载保留仍在新规则集里的 rule_id 的计时/已触发状态：
        # 平台每次改规则都会下发全量 rule/config，若每次都清空状态，
        # 已触发的规则会在重载后重复触发（Gemini second-opinion 指出）。
        # 规则本身被改动/删除时，对应状态按条件重评自然复位。
        old_since = getattr(self, "_satisfied_since", {})
        old_triggered = getattr(self, "_triggered", set())
        old_missed = getattr(self, "_missed", {})
        with open(self.rules_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        rules = data["rules"] if isinstance(data, dict) else data
        self.rules = rules
        new_ids = {r.get("id") for r in self.rules}
        self._satisfied_since = {k: v for k, v in old_since.items() if k in new_ids}
        self._triggered = {k for k in old_triggered if k in new_ids}
        self._missed = {k: v for k, v in old_missed.items() if k in new_ids}
        log.info("已加载 %d 条规则（来自 %s）", len(self.rules), self.rules_path)
        return self.rules

    def reload(self):
        return self.load()

    def reset_for_metric(self, metric, reading=None):
        """演示手动设定某指标后，重置含该指标规则的状态，让新设定立刻生效。

        传 reading（设定后的即时快照）时按“该触发就重新触发、该复位就复位”处理：
        - 触发条件已满足：清掉已触发锁，本帧重新触发（打开执行器）；
        - 触发条件不满足：保留已触发锁，交给 evaluate 走复位口径，
          数值确实回到复位阈值另一侧时会执行复位动作（关闭执行器）；
        - 处于迟滞保持带内：保持原状态，不动作。
        不传 reading 时退化为旧行为（全部清空，仅重新评估触发）。
        """
        reset_ids = []
        for rule in self.rules:
            conditions = rule.get("conditions", [])
            if not any(c.get("metric") == metric for c in conditions):
                continue
            rid = rule.get("id")
            if reading is not None:
                met = bool(conditions) and all(_eval_condition(reading, c) for c in conditions)
                if not met:
                    # 不满足触发条件：不动已触发锁，让 evaluate 判断是否需要复位动作
                    if rid in self._satisfied_since:
                        self._satisfied_since.pop(rid, None)
                        self._missed.pop(rid, None)
                        reset_ids.append(rid)
                    continue
            self._triggered.discard(rid)
            self._satisfied_since.pop(rid, None)
            self._missed.pop(rid, None)
            reset_ids.append(rid)
        return reset_ids

    def evaluate(self, reading, now=None):
        """评估一条传感器数据，返回事件列表（触发与复位两类）。

        每项：{"kind": "trigger"|"reset", "rule": rule, "actions": [...],
               "alarm": {...}|None, "value": ...}
        kind=trigger 为条件首次满足（上升沿）；kind=reset 为条件离开迟滞带、
        规则复位（此时执行复位动作，通常用于关闭执行器）。
        now 为数据时间戳（epoch 秒），便于测试注入；不传则用当前时间。
        """
        now = time.time() if now is None else now
        fired = []
        for rule in self.rules:
            if not rule.get("enabled", True):
                continue
            rid = rule.get("id")
            conditions = rule.get("conditions", [])
            met = bool(conditions) and all(_eval_condition(reading, c) for c in conditions)
            if rid in self._triggered:
                # 已触发：只有全部条件都离开迟滞带（复位口径）才复位
                if not all(_eval_condition(reading, c, for_reset=True)
                           for c in conditions):
                    self._satisfied_since.pop(rid, None)
                    self._triggered.discard(rid)
                    self._missed.pop(rid, None)
                    # 复位时执行复位动作（如 CO2 回落到 <=950 关新风）
                    _trigger_actions, reset_actions = _split_actions(rule)
                    if reset_actions:
                        value = reading.get(conditions[0]["metric"]) if conditions else None
                        fired.append({"kind": "reset", "rule": rule,
                                      "actions": reset_actions, "alarm": None,
                                      "value": value})
                        log.info("规则复位 R%s %s（value=%s），执行复位动作 %d 个",
                                 rid, rule.get("name"), value, len(reset_actions))
                continue
            if not met:
                # 计时中：容错期内连续不满足不归零计时，超过才归零
                grace = rule.get("grace_ticks") or 0
                if rid in self._satisfied_since and grace > 0:
                    self._missed[rid] = self._missed.get(rid, 0) + 1
                    if self._missed[rid] <= grace:
                        continue
                self._satisfied_since.pop(rid, None)
                self._missed.pop(rid, None)
                continue
            self._missed.pop(rid, None)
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
            trigger_actions, _reset = _split_actions(rule)
            fired.append({"kind": "trigger", "rule": rule, "actions": trigger_actions,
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
