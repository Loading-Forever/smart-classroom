"""课堂专注度模拟评分（UC09，原型模拟）。

口径：班级整体专注度模拟分，由最近 1 分钟在室人数稳定性推导：
  changes = 1 分钟内（12 条读数，5 秒一条）人数发生变化的次数
  score = max(0.60, 1.0 - 0.03 * changes)，保留 2 位小数
每 12 条读数返回一条事件，由主循环发布到 classroom/101/focus。
明确声明：原型模拟分，不代表真实专注度测量；真实部署需结合
抬头率、举手等视觉信号再做算法。
"""
try:
    from .beijing_time import now_beijing
except ImportError:  # 直接 python gateway/focus_sim.py 运行时
    from beijing_time import now_beijing

WINDOW = 12  # 12 条读数 = 1 分钟


class FocusSim:
    def __init__(self):
        self._window = []

    def tick(self, occupancy, ts=None):
        """喂一条人数读数；凑满 1 分钟窗口时返回一条专注度事件，否则返回 None。"""
        self._window.append(occupancy)
        if len(self._window) < WINDOW:
            return None
        changes = sum(1 for a, b in zip(self._window, self._window[1:]) if a != b)
        score = round(max(0.60, 1.0 - 0.03 * changes), 2)
        self._window.clear()
        return {
            "room": "101",
            "ts": ts or now_beijing().strftime("%Y-%m-%d %H:%M:%S"),
            "focus_score": score,
            "basis": "occupancy_stability",
            "changes": changes,
            "note": "原型模拟：由在室人数稳定性推导，非真实专注度测量",
        }
