"""传感器模拟器：每 5 秒生成一条教室 101 的传感器数据。

基准值：温度 22±2℃（缓慢漂移）、湿度 45±5%、光照白天 500±80lux、
CO2 为有状态闭环模型：新风关且有人时向 700+人数×25ppm 上升，新风开时向约 650+人数×8ppm 下降；在室人数 0~40、
烟雾默认 false。

场景模式由环境变量 SCENARIO 或 --scenario 控制：
normal（默认）/ co2-high / light-low / smoke / empty。
"""
import math
import os
import random

try:
    from .beijing_time import now_beijing
except ImportError:  # 直接 python gateway/sensor_sim.py 运行时
    from beijing_time import now_beijing

ROOM = "101"

# 上课时段（用于人数模型）：与 schedule.json 的课表大体一致
CLASS_WINDOWS = [((8, 0), (9, 40)), ((10, 0), (11, 40)), ((14, 0), (15, 40)),
                 ((16, 0), (17, 40)), ((19, 0), (20, 40))]


def _in_class_window(now):
    hm = (now.hour, now.minute)
    for (sh, sm), (eh, em) in CLASS_WINDOWS:
        if (sh, sm) <= hm < (eh, em):
            return True
    return False


OVERRIDE_RANGES = {
    "temperature": (10.0, 35.0),
    "humidity": (0.0, 100.0),
    "light": (0.0, 2000.0),
    "co2": (400.0, 3000.0),
    "occupancy": (0, 60),
}


def validate_override(metric, value):
    """校验演示手动设定；返回规范化值，非法抛 ValueError。"""
    if metric == "smoke":
        if not isinstance(value, bool):
            raise ValueError("smoke 必须是布尔值")
        return value
    if metric not in OVERRIDE_RANGES:
        raise ValueError(f"未知传感器指标: {metric}")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{metric} 必须是数值")
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(f"{metric} 必须是有限数")
    lo, hi = OVERRIDE_RANGES[metric]
    if not lo <= value <= hi:
        raise ValueError(f"{metric} 必须在 {lo} 到 {hi} 之间")
    if metric == "occupancy":
        if int(value) != value:
            raise ValueError("occupancy 必须是整数")
        return int(value)
    return float(value)


class SensorSim:
    def __init__(self, scenario=None, seed=None):
        self.scenario = scenario or os.environ.get("SCENARIO", "normal")
        self.rng = random.Random(seed)
        self.temperature = 22.0
        self.humidity = 45.0
        self.occupancy = 0
        self.co2 = 750.0
        self.light = 500.0
        self.elapsed_s = 0.0  # 自启动以来的秒数（场景爬升用）
        self._tick = 0
        self.smoke = False
        self._smoke_override = None
        self._occupancy_override = None
        self._exact_next = set()

    def apply_override(self, metric, value):
        """把演示设定写入模拟器状态；下一帧原样上报，随后按闭环模型演化。

        人数与烟雾为保持型设定，直到恢复自动；其余指标是状态注入，
        不会冻结数值。返回规范化后的设定值。
        """
        value = validate_override(metric, value)
        if metric == "smoke":
            self._smoke_override = value
            self.smoke = value
        elif metric == "occupancy":
            self._occupancy_override = value
            self.occupancy = value
            self._exact_next.add(metric)
        else:
            setattr(self, metric, value)
            self._exact_next.add(metric)
        return value

    def reset_override(self, metric=None):
        """恢复自动模拟。metric=None 时恢复全部；当前状态保留并继续演化。"""
        metrics = [metric] if metric else [
            "temperature", "humidity", "light", "co2", "occupancy", "smoke"]
        for name in metrics:
            if name not in OVERRIDE_RANGES and name != "smoke":
                raise ValueError(f"未知传感器指标: {name}")
            self._exact_next.discard(name)
            if name == "occupancy":
                self._occupancy_override = None
            elif name == "smoke":
                self._smoke_override = None
                self.smoke = False
        return metrics

    def snapshot_reading(self, now=None):
        """按当前状态即时生成一条读数，不推进模拟时间、不消耗随机数。

        用于“演示手动设定后立即评估规则”：不必等下一个采集周期（默认 5 秒），
        收到设定就用设定值触发一次规则/动作，主循环的下一帧仍照常演化。
        与 next_reading 的字段保持一致，避免下游（平台入库、看板）字段缺失。
        """
        now = now or now_beijing()
        return {
            "room": ROOM,
            "ts": now.isoformat(timespec="seconds"),
            "temperature": round(float(self.temperature), 1),
            "humidity": round(float(self.humidity), 1),
            "light": int(self.light),
            "co2": int(self.co2),
            "occupancy": int(self.occupancy),
            "smoke": bool(self.smoke),
            "replayed": False,
        }

    def next_reading(self, interval_s=5.0, now=None, devices=None):
        now = now or now_beijing()
        self.elapsed_s += interval_s
        self._tick += 1
        rng = self.rng

        devices = devices or {}
        def device_on(name):
            state = devices.get(name) or {}
            return isinstance(state, dict) and state.get("state") == "on"
        def approach(current, target, tau_s):
            alpha = 1.0 - math.exp(-max(interval_s, 0.0) / tau_s)
            return current + (target - current) * alpha

        # --- 温度：空调开时向设定温度收敛，关时向室温基准漂移 ---
        ac = devices.get("ac") or {}
        if "temperature" not in self._exact_next:
            if device_on("ac"):
                temp_target = float(ac.get("temperature", 24) or 24)
                self.temperature = approach(self.temperature, temp_target, 180.0)
            else:
                self.temperature = approach(self.temperature, 22.0, 600.0)
            self.temperature += rng.uniform(-0.03, 0.03)
        self.temperature = max(10.0, min(35.0, self.temperature))
        # --- 湿度：向 45% 缓慢漂移 ---
        if "humidity" not in self._exact_next:
            self.humidity += (45.0 - self.humidity) * 0.05 + rng.uniform(-1.0, 1.0)
        self.humidity = max(0.0, min(100.0, self.humidity))

        # --- 在室人数：上课时段 25~35，课间/非上课时段 0~5 ---
        if self._occupancy_override is not None:
            self.occupancy = self._occupancy_override
        elif self.scenario == "empty":
            target_lo, target_hi = 0, 0
        elif _in_class_window(now):
            target_lo, target_hi = 25, 35
        else:
            target_lo, target_hi = 0, 5
        if self._occupancy_override is None:
            target = rng.randint(target_lo, target_hi)
            # 人数平滑移动（课间随机进出，不跳变）
            step = rng.randint(0, 3)
            if self.occupancy < target:
                self.occupancy = min(target, self.occupancy + step)
            elif self.occupancy > target:
                self.occupancy = max(target, self.occupancy - step)
            if self.scenario == "empty":
                self.occupancy = 0

        # --- 光照：有状态收敛；灯开时叠加照明增益 ---
        light_target = 200.0 if self.scenario == "light-low" else 500.0
        if device_on("light"):
            brightness = float((devices.get("light") or {}).get("brightness", 100) or 100)
            light_target += 350.0 * max(0.0, min(brightness, 100.0)) / 100.0
        if "light" not in self._exact_next:
            self.light = approach(self.light, light_target, 20.0)
            light = self.light + rng.randint(-15, 15)
            if self.scenario == "light-low" and not device_on("light"):
                light = max(150.0, min(250.0, light))
        else:
            light = self.light

        # --- CO2 闭环：新风开时数分钟内下降，关且有人时逐步上升 ---
        if "co2" in self._exact_next:
            pass
        elif device_on("fresh_air"):
            co2_target = 650.0 + self.occupancy * 8.0
            self.co2 = approach(self.co2, co2_target, 90.0)
        else:
            co2_target = 700.0 + self.occupancy * 25.0
            if self.scenario == "co2-high":
                ramp = min(self.elapsed_s / 60.0, 1.0)
                co2_target = max(co2_target, 700.0 + ramp * 550.0 + self.occupancy * 10.0)
            self.co2 = approach(self.co2, co2_target, 240.0)
        self.co2 = max(400.0, min(3000.0, self.co2))
        co2 = self.co2 if "co2" in self._exact_next else self.co2 + rng.randint(-4, 4)

        # --- 烟雾：默认 false；smoke 场景在启动后第 15~35 秒为 true ---
        if self._smoke_override is not None:
            smoke = self._smoke_override
        else:
            smoke = False
            if self.scenario == "smoke" and 15 <= self.elapsed_s < 35:
                smoke = True
        self.smoke = smoke
        self._exact_next.clear()

        return {
            "room": ROOM,
            "ts": now.isoformat(timespec="seconds"),
            "temperature": round(self.temperature, 1),
            "humidity": round(self.humidity, 1),
            "light": int(light),
            "co2": int(co2),
            "occupancy": int(self.occupancy),
            "smoke": smoke,
            "replayed": False,
        }
