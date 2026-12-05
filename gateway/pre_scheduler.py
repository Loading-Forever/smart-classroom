"""课前准备调度器（扩展 UC11，可砍）。

读 schedule.json；环境变量 PREP_DEMO_MINUTES（默认 20，演示可设 1）：
当 now >= 上课时间 - PREP 分钟 且当天尚未准备过该节课，执行准备：
投影开、灯开、空调设 24℃、新风开，并发布 control/result（source=prep）。
演示加速（PREP_DEMO_MINUTES=1）同样在这里说明：只是把“提前量”
从 20 分钟改成 1 分钟，不改课表时间本身。
"""
import json
import logging
import os
from datetime import datetime, timedelta

log = logging.getLogger("gateway.prep")

PREP_ACTIONS = [
    {"device": "projector", "action": "on", "params": {}},
    {"device": "light", "action": "on", "params": {"brightness": 100}},
    {"device": "ac", "action": "on", "params": {"mode": "cool", "temperature": 24}},
    {"device": "fresh_air", "action": "on", "params": {}},
]


def load_schedule(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        return data.get("classes", [])
    return data


def prep_minutes():
    try:
        return int(os.environ.get("PREP_DEMO_MINUTES", "20"))
    except ValueError:
        return 20


def check_due(classes, now, prep_min, prepared):
    """返回到点且尚未准备过的课。prepared 为已准备过的课 key 集合（原地更新）。

    课 key：f"{date} {start}-{course}"。触发窗口：[start-prep, start)。
    now 必须是北京时间墙钟时间（gateway/beijing_time.py 的 now_beijing()），
    课表时间按北京时间写；机器系统时区是什么不影响比较。
    """
    due = []
    for cls in classes:
        try:
            start = datetime.strptime(f"{cls['date']} {cls['start']}", "%Y-%m-%d %H:%M")
        except (KeyError, ValueError):
            continue
        key = f"{cls['date']} {cls['start']}-{cls.get('course', '')}"
        if key in prepared:
            continue
        if start - timedelta(minutes=prep_min) <= now < start:
            prepared.add(key)
            due.append(cls)
            log.info("课前准备：%s %s-%s《%s》到点（提前 %s 分钟）",
                     cls["date"], cls["start"], cls.get("end", ""),
                     cls.get("course", ""), prep_min)
    return due
