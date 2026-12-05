"""北京时间工具（时区修复，2026-12-05）。与 gateway/beijing_time.py 同款，
网关与后端可分开部署，各自一份，互不依赖。

课表按北京时间写，业务时间戳（考勤、手控日志、告警确认、设备最近上报）
统一取北京时间，与机器系统时区无关；返回 naive 墙钟时间。
数据库 created_at 仍是 SQLite 的 func.now()（UTC），仅作审计列，不参与业务时间比较。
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
