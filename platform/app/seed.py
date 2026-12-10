"""种子数据：建表后自动执行，幂等（已存在则跳过）。

用户：admin/admin123、teacher/teacher123、student/student123（密码明文存原型库，
生产须哈希）；教室 101；设备 10 个；课表一周示例（含 2026-12-02 三节课）；
6 条规则（与网关 rules.json 一致）；情景 2 个。
"""
import json

from .database import SessionLocal
from .models import Classroom, ControlRule, Device, SceneMode, Schedule, SysUser

USERS = [
    ("admin", "admin123", "admin"),
    ("teacher", "teacher123", "teacher"),
    ("student", "student123", "student"),
]

# 2026-12-02 是周三（weekday=2）
SCHEDULES = [
    # 周一 2026-11-30
    ("101", "数据库原理", "张老师", "2026-11-30", "08:00", "09:40", 0),
    ("101", "数据统计", "李老师", "2026-11-30", "10:00", "11:40", 0),
    # 周二 2026-12-01
    ("101", "机器学习", "王老师", "2026-12-01", "08:00", "09:40", 1),
    ("101", "计算机系统结构", "赵老师", "2026-12-01", "10:00", "11:40", 1),
    # 周三 2026-12-02（演示日）
    ("101", "编译原理", "许老师", "2026-12-02", "08:00", "09:40", 2),
    ("101", "微机原理", "陈老师", "2026-12-02", "10:00", "11:40", 2),
    ("101", "软件工程实验", "贾老师", "2026-12-02", "14:00", "15:40", 2),
    # 周四 2026-12-03
    ("101", "软件工程", "贾老师", "2026-12-03", "08:00", "09:40", 3),
    ("101", "习近平新时代中国特色社会主义思想概论", "孙老师", "2026-12-03", "10:00", "11:40", 3),
    # 周五 2026-12-04（无课，留空作对照）
    # 周六 2026-12-05
    ("101", "编译原理", "许老师", "2026-12-05", "08:00", "09:40", 5),
    ("101", "数据库原理", "张老师", "2026-12-05", "10:00", "11:40", 5),
]

DEVICES = [
    # 5 传感器
    ("temp_humidity", "温湿度传感器", "sensor", "temp_humidity"),
    ("light_sensor", "光照传感器", "sensor", "light"),
    ("co2_sensor", "CO2 传感器", "sensor", "co2"),
    ("pir_sensor", "人体红外传感器", "sensor", "pir"),
    ("smoke_sensor", "烟雾传感器", "sensor", "smoke"),
    # 5 执行器
    ("light", "灯光", "actuator", "light"),
    ("ac", "空调", "actuator", "ac"),
    ("fresh_air", "新风/风扇", "actuator", "fresh_air"),
    ("projector", "投影仪", "actuator", "projector"),
    ("curtain", "幕布", "actuator", "curtain"),
]

# 条件里的 hysteresis 是迟滞量（与阈值同单位）：R1 触发 >1000、复位 <=950；
# R2 触发 <300、复位 >=350；R3 触发 >26、复位 <=25；R4 触发 <18、复位 >=19。
# R5 的 grace_ticks=2：计时中人数偶尔跳变 1~2 条读数不打断 600 秒计时。
RULES = [
    ("CO2超标开新风", "warning", None, 0,
     [{"metric": "co2", "operator": ">", "value": 1000, "hysteresis": 50}],
     [{"device": "fresh_air", "action": "on", "params": {}},
      {"device": "fresh_air", "action": "off", "params": {}, "when": "reset"}]),
    ("光照不足开灯", "warning", None, 0,
     [{"metric": "light", "operator": "<", "value": 300, "hysteresis": 50}],
     [{"device": "light", "action": "on", "params": {"brightness": 100}}]),
    ("温度过高空调制冷", "warning", None, 0,
     [{"metric": "temperature", "operator": ">", "value": 26, "hysteresis": 1}],
     [{"device": "ac", "action": "set", "params": {"temperature": 24, "mode": "cool"}},
      {"device": "ac", "action": "off", "params": {}, "when": "reset"}]),
    ("温度过低空调制热", "warning", None, 0,
     [{"metric": "temperature", "operator": "<", "value": 18, "hysteresis": 1}],
     [{"device": "ac", "action": "set", "params": {"temperature": 24, "mode": "heat"}},
      {"device": "ac", "action": "off", "params": {}, "when": "reset"}]),
    ("无人10分钟关灯关空调", "info", 600, 2,
     [{"metric": "occupancy", "operator": "==", "value": 0}],
     [{"device": "light", "action": "off", "params": {}},
      {"device": "ac", "action": "off", "params": {}}]),
    ("烟雾告警开新风", "critical", None, 0,
     [{"metric": "smoke", "operator": "==", "value": True}],
     [{"device": "fresh_air", "action": "on", "params": {}}]),
]

SCENES = [
    ("上课模式", "灯开、空调 24℃、新风开、投影开",
     [{"device": "light", "action": "on", "params": {"brightness": 100}},
      {"device": "ac", "action": "set", "params": {"temperature": 24, "mode": "cool"}},
      {"device": "fresh_air", "action": "on", "params": {}},
      {"device": "projector", "action": "on", "params": {}}]),
    ("下课模式", "灯关、空调关、新风关、投影关",
     [{"device": "light", "action": "off", "params": {}},
      {"device": "ac", "action": "off", "params": {}},
      {"device": "fresh_air", "action": "off", "params": {}},
      {"device": "projector", "action": "off", "params": {}}]),
]


def seed(db=None):
    own = db is None
    db = db or SessionLocal()
    try:
        if db.query(SysUser).count() == 0:
            for username, password, role in USERS:
                db.add(SysUser(username=username, password=password, role=role))
        if db.query(Classroom).count() == 0:
            db.add(Classroom(room="101", name="智慧教室 101", capacity=60))
        if db.query(Device).count() == 0:
            for code, name, category, kind in DEVICES:
                db.add(Device(code=code, name=name, category=category, kind=kind,
                              room="101", status="online", state="off"))
        if db.query(Schedule).count() == 0:
            for room, course, teacher, date, st, et, wd in SCHEDULES:
                db.add(Schedule(room=room, course_name=course, teacher=teacher,
                                date=date, start_time=st, end_time=et, weekday=wd))
        if db.query(ControlRule).count() == 0:
            for name, level, duration_s, grace_ticks, conds, acts in RULES:
                db.add(ControlRule(name=name, level=level, duration_s=duration_s,
                                   grace_ticks=grace_ticks,
                                   conditions=json.dumps(conds, ensure_ascii=False),
                                   actions=json.dumps(acts, ensure_ascii=False)))
        if db.query(SceneMode).count() == 0:
            for name, desc, params in SCENES:
                db.add(SceneMode(name=name, description=desc,
                                 params=json.dumps(params, ensure_ascii=False)))
        db.commit()
    finally:
        if own:
            db.close()


if __name__ == "__main__":
    from .database import Base, engine
    Base.metadata.create_all(bind=engine)
    seed()
    print("seed done")
