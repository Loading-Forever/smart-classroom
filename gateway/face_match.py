"""人脸考勤模拟（UC08，只做模拟）。

演示样本库 5 条占位标签：演示样本-01..05。
模拟逻辑：上课开始后 5 分钟内，每 30 秒模拟 1 条考勤事件发到
classroom/101/attendance，confidence 随机 0.85~0.98，
约 5% 概率 result=failed（走教师手动补签）。

原型模拟，真实部署需自愿提供的样本照片。
"""
import argparse
import logging
import random
from datetime import datetime, timedelta

try:
    from .beijing_time import now_beijing, now_beijing_iso
except ImportError:  # 直接 python gateway/face_match.py 运行时
    from beijing_time import now_beijing, now_beijing_iso

from .mqtt_client import GatewayMQTT, TOPIC_ATTENDANCE

log = logging.getLogger("gateway.face")

SAMPLES = [f"演示样本-{i:02d}" for i in range(1, 6)]


def make_event(rng=None):
    """生成一条模拟考勤事件（不发网，只构造数据，便于测试）。"""
    rng = rng or random
    label = rng.choice(SAMPLES)
    confidence = round(rng.uniform(0.85, 0.98), 2)
    result = "failed" if rng.random() < 0.05 else "matched"
    return {"student_label": label, "result": result,
            "confidence": confidence,
            "ts": now_beijing_iso()}


class AttendanceSimulator:
    """上课开始后 5 分钟窗口内每 30 秒发 1 条。"""

    def __init__(self, mqtt_client, classes):
        self.mqtt = mqtt_client
        self.classes = classes  # schedule.json 的 classes 列表
        self._last_emit = None

    def tick(self, now=None):
        now = now or now_beijing()
        for cls in self.classes:
            try:
                start = datetime.strptime(f"{cls['date']} {cls['start']}", "%Y-%m-%d %H:%M")
            except (KeyError, ValueError):
                continue
            if start <= now < start + timedelta(minutes=5):
                if self._last_emit is None or (now - self._last_emit).total_seconds() >= 30:
                    self._last_emit = now
                    event = make_event()
                    ok = self.mqtt.publish(TOPIC_ATTENDANCE, event)
                    log.info("考勤模拟：%s result=%s confidence=%s（发布 %s）",
                             event["student_label"], event["result"],
                             event["confidence"], "成功" if ok else "失败/离线")
                    return event
        return None


def main():
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="人脸考勤模拟（原型模拟）")
    parser.add_argument("--once", action="store_true", help="立即发一条考勤事件")
    args = parser.parse_args()
    if not args.once:
        parser.print_help()
        return
    mqtt_client = GatewayMQTT()
    mqtt_client.start()
    import time
    for _ in range(50):  # 最多等 5 秒连 broker
        if mqtt_client.is_connected():
            break
        time.sleep(0.1)
    event = make_event()
    ok = mqtt_client.publish(TOPIC_ATTENDANCE, event)
    print(f"考勤事件：{event} 发布={'成功' if ok else '失败（broker 未连接）'}", flush=True)
    mqtt_client.stop()


if __name__ == "__main__":
    main()
