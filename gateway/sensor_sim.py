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
        if device_on("ac"):
            temp_target = float(ac.get("temperature", 24) or 24)
            self.temperature = approach(self.temperature, temp_target, 180.0)
        else:
            self.temperature = approach(self.temperature, 22.0, 600.0)
        self.temperature += rng.uniform(-0.03, 0.03)
        self.temperature = max(16.0, min(32.0, self.temperature))
        # --- 湿度：向 45% 缓慢漂移 ---
        self.humidity += (45.0 - self.humidity) * 0.05 + rng.uniform(-1.0, 1.0)
        self.humidity = max(30.0, min(65.0, self.humidity))

        # --- 在室人数：上课时段 25~35，课间/非上课时段 0~5 ---
        if self.scenario == "empty":
            target_lo, target_hi = 0, 0
        elif _in_class_window(now):
            target_lo, target_hi = 25, 35
        else:
            target_lo, target_hi = 0, 5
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
        self.light = approach(self.light, light_target, 20.0)
        light = self.light + rng.randint(-15, 15)
        if self.scenario == "light-low" and not device_on("light"):
            light = max(150.0, min(250.0, light))

        # --- CO2 闭环：新风开时数分钟内下降，关且有人时逐步上升 ---
        if device_on("fresh_air"):
            co2_target = 650.0 + self.occupancy * 8.0
            self.co2 = approach(self.co2, co2_target, 90.0)
        else:
            co2_target = 700.0 + self.occupancy * 25.0
            if self.scenario == "co2-high":
                ramp = min(self.elapsed_s / 60.0, 1.0)
                co2_target = max(co2_target, 700.0 + ramp * 550.0 + self.occupancy * 10.0)
            self.co2 = approach(self.co2, co2_target, 240.0)
        self.co2 = max(400.0, min(2500.0, self.co2))
        co2 = self.co2 + rng.randint(-4, 4)

        # --- 烟雾：默认 false；smoke 场景在启动后第 15~35 秒为 true ---
        smoke = False
        if self.scenario == "smoke" and 15 <= self.elapsed_s < 35:
            smoke = True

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
