"""北京时间工具（时区修复，2026-12-05）。

课表（schedule.json）按北京时间写，但网关原来用 naive datetime.now()，
机器系统时区是 UTC 时就对不上：2026-12-05 周六真实窗口，07:40 的课前准备
和 08:00 的考勤都没触发（按 UTC 算要到 15:40/16:00 才触发）。
此后全系统业务时间统一取北京时间（Asia/Shanghai），与机器系统时区无关；
返回 naive（不带 tzinfo）的北京时间墙钟时间，与课表里的 naive 时间直接比较。

优先用 zoneinfo；Windows 自带 Python 没有系统时区库时回落到固定 +8
（中国自 1991 年起不实行夏令时，+8 全年恒定，与 Asia/Shanghai 等价）。
"""
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    _BEIJING_TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # Windows 无 tzdata 等情况：回落固定 +8
    _BEIJING_TZ = timezone(timedelta(hours=8))


def now_beijing():
    """当前北京时间（naive 墙钟时间）。"""
    return datetime.now(_BEIJING_TZ).replace(tzinfo=None)


def now_beijing_iso():
    """当前北京时间，ISO 8601 字符串（秒级）。"""
    return now_beijing().isoformat(timespec="seconds")
