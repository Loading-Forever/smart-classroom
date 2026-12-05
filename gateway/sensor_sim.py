"""传感器模拟器：每 5 秒生成一条教室 101 的传感器数据。

基准值：温度 22±2℃（缓慢漂移）、湿度 45±5%、光照白天 500±80lux、
CO2 基础 700ppm 且随在室人数上升（每人约 +25ppm）、在室人数 0~40、
烟雾默认 false。

场景模式由环境变量 SCENARIO 或 --scenario 控制：
normal（默认）/ co2-high / light-low / smoke / empty。
"""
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
        self.elapsed_s = 0.0  # 自启动以来的秒数（场景爬升用）
        self._tick = 0

    def next_reading(self, interval_s=5.0, now=None):
        now = now or now_beijing()
        self.elapsed_s += interval_s
        self._tick += 1
        rng = self.rng

        # --- 温度：向 22℃ 缓慢漂移的随机游走 ---
        self.temperature += (22.0 - self.temperature) * 0.05 + rng.uniform(-0.15, 0.15)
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

        # --- 光照：白天 500±80lux ---
        light = 500 + rng.randint(-80, 80)
        if self.scenario == "light-low":
            light = rng.randint(150, 250)

        # --- CO2：基础 700ppm + 每人约 25ppm ---
        co2 = 700 + self.occupancy * 25 + rng.randint(-20, 20)
        if self.scenario == "co2-high":
            # 60 秒内爬升到 1100~1300ppm
            ramp = min(self.elapsed_s / 60.0, 1.0)
            co2 = int(700 + ramp * rng.randint(450, 600) + self.occupancy * 10)
        co2 = max(400, co2)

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
