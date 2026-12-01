"""12 张表，表名与实验二设计一致（见 CONTRACT.md 第 4 节）。

变长结构（规则 conditions/actions、情景参数、控制 params）用 TEXT 存 JSON。
sensor_data 平台侧只存分钟级聚合：每房间每分钟一行，含各指标 avg/min/max
与样本数 sample_count；网关本地缓冲库存原始 5 秒数据。
"""
import json

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Text, func

from .database import Base


def _json_default():
    return "[]"


class SysUser(Base):
    __tablename__ = "sys_user"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    # 原型做法：密码明文存库。生产必须改 bcrypt/argon2 等哈希存储。
    password = Column(String(128), nullable=False)
    role = Column(String(32), nullable=False, default="student")  # admin/teacher/student
    created_at = Column(DateTime, server_default=func.now())


class Classroom(Base):
    __tablename__ = "classroom"
    id = Column(Integer, primary_key=True, index=True)
    room = Column(String(16), unique=True, nullable=False, index=True)  # "101"
    name = Column(String(64), nullable=False)
    capacity = Column(Integer, nullable=False, default=60)
    created_at = Column(DateTime, server_default=func.now())


class Schedule(Base):
    __tablename__ = "schedule"
    id = Column(Integer, primary_key=True, index=True)
    room = Column(String(16), nullable=False, default="101")
    course_name = Column(String(128), nullable=False)
    teacher = Column(String(64), default="")
    date = Column(String(16), nullable=False)        # YYYY-MM-DD
    start_time = Column(String(8), nullable=False)   # HH:MM
    end_time = Column(String(8), nullable=False)     # HH:MM
    weekday = Column(Integer, nullable=False, default=0)  # 0=周一..6=周日
    created_at = Column(DateTime, server_default=func.now())


class Device(Base):
    __tablename__ = "device"
    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(64), unique=True, nullable=False, index=True)  # temp_humidity/light/...
    name = Column(String(64), nullable=False)
    category = Column(String(16), nullable=False)  # sensor / actuator
    kind = Column(String(64), nullable=False)      # temp_humidity, light, co2, pir, smoke, ac...
    room = Column(String(16), nullable=False, default="101")
    status = Column(String(16), nullable=False, default="online")  # online/offline
    state = Column(String(64), nullable=False, default="off")      # on/off/数值等简写
    created_at = Column(DateTime, server_default=func.now())
    # 最近上报/状态变更时间：任何 UPDATE 自动刷新（供设备管理页“最近上报”列）。
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class SensorData(Base):
    """分钟级聚合行：room + minute_ts 唯一（一分钟一行）。"""
    __tablename__ = "sensor_data"
    id = Column(Integer, primary_key=True, index=True)
    room = Column(String(16), nullable=False, default="101", index=True)
    minute_ts = Column(String(16), nullable=False, index=True)  # YYYY-MM-DDTHH:MM
    temp_avg = Column(Float)
    temp_min = Column(Float)
    temp_max = Column(Float)
    hum_avg = Column(Float)
    hum_min = Column(Float)
    hum_max = Column(Float)
    light_avg = Column(Float)
    light_min = Column(Float)
    light_max = Column(Float)
    co2_avg = Column(Float)
    co2_min = Column(Float)
    co2_max = Column(Float)
    sample_count = Column(Integer, nullable=False, default=0)
    replayed_count = Column(Integer, nullable=False, default=0)  # 补传样本数
    note = Column(Text, default="")  # 如“含补传数据 replayed=true”
    created_at = Column(DateTime, server_default=func.now())


class ControlRule(Base):
    __tablename__ = "control_rule"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(128), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    level = Column(String(16), nullable=False, default="warning")  # info/warning/critical
    conditions = Column(Text, nullable=False, default=_json_default)  # JSON list
    actions = Column(Text, nullable=False, default=_json_default)     # JSON list
    duration_s = Column(Integer, nullable=True)  # 条件持续满足该秒数才触发
    grace_ticks = Column(Integer, nullable=False, default=0)  # 计时中连续不满足的容错读数条数
    created_at = Column(DateTime, server_default=func.now())

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "enabled": bool(self.enabled),
            "level": self.level,
            "conditions": json.loads(self.conditions or "[]"),
            "actions": json.loads(self.actions or "[]"),
            "duration_s": self.duration_s,
            "grace_ticks": self.grace_ticks or 0,
        }


class AttendanceRecord(Base):
    __tablename__ = "attendance_record"
    id = Column(Integer, primary_key=True, index=True)
    student_label = Column(String(128), nullable=False)
    result = Column(String(32), nullable=False, default="matched")  # matched/failed/manual
    confidence = Column(Float, nullable=True)
    source = Column(String(16), nullable=False, default="mqtt")  # mqtt/manual
    date = Column(String(16), nullable=False)  # YYYY-MM-DD（由 ts 派生）
    ts = Column(String(32), nullable=False)
    created_at = Column(DateTime, server_default=func.now())


class FocusRecord(Base):
    __tablename__ = "focus_record"
    id = Column(Integer, primary_key=True, index=True)
    room = Column(String(16), nullable=False, default="101")
    student_label = Column(String(64), default="")
    focus_score = Column(Float, nullable=True)  # 0~1 专注度（原型占位）
    ts = Column(String(32), nullable=False)
    note = Column(Text, default="")
    created_at = Column(DateTime, server_default=func.now())


class AlarmRecord(Base):
    __tablename__ = "alarm_record"
    id = Column(Integer, primary_key=True, index=True)
    room = Column(String(16), nullable=False, default="101")
    level = Column(String(16), nullable=False)  # info/warning/critical
    type = Column(String(32), nullable=False)   # co2_high/light_low/temp_high/...
    message = Column(Text, nullable=False, default="")
    value = Column(Float, nullable=True)
    ts = Column(String(32), nullable=False)
    ack = Column(Boolean, nullable=False, default=False)
    ack_at = Column(String(32), nullable=True)
    created_at = Column(DateTime, server_default=func.now())


class ControlLog(Base):
    """命令生命周期：pending -> done / failed（借鉴 smartgrow-ai 的 Pending->Acked->Completed）。"""
    __tablename__ = "control_log"
    id = Column(Integer, primary_key=True, index=True)
    device = Column(String(64), nullable=False)
    action = Column(String(16), nullable=False)  # on/off/set
    params = Column(Text, nullable=False, default="{}")  # JSON
    source = Column(String(16), nullable=False, default="manual")  # manual/rule/scene
    rule_id = Column(Integer, nullable=True)
    status = Column(String(16), nullable=False, default="pending")  # pending/done/failed
    ts = Column(String(32), nullable=False)        # 下发时间
    result_ts = Column(String(32), nullable=True)  # 网关回执时间
    created_at = Column(DateTime, server_default=func.now())


class OccupancyRecord(Base):
    __tablename__ = "occupancy_record"
    id = Column(Integer, primary_key=True, index=True)
    room = Column(String(16), nullable=False, default="101", index=True)
    occupancy = Column(Integer, nullable=False, default=0)
    ts = Column(String(32), nullable=False)
    source = Column(String(16), nullable=False, default="sensor")
    created_at = Column(DateTime, server_default=func.now())


class SceneMode(Base):
    __tablename__ = "scene_mode"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(64), nullable=False)
    description = Column(Text, default="")
    params = Column(Text, nullable=False, default="[]")  # JSON list: [{device, action, params}]
    created_at = Column(DateTime, server_default=func.now())

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description or "",
            "params": json.loads(self.params or "[]"),
        }
