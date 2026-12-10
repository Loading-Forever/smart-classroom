"""MQTT 订阅线程（paho-mqtt，后台线程）。

订阅：classroom/101/sensor/data、classroom/101/control/result、
      classroom/101/alarm、classroom/101/attendance、classroom/101/occupancy、
      classroom/101/focus。
发布：classroom/101/rule/config（全量规则，启动时 + 每次改规则后）、
      classroom/101/control/cmd（手动控制 / 情景下发）、
      classroom/101/sensor/override（演示手动设定传感器模拟值）。

断线重连：reconnect_delay_set(1, 30)；broker_connected 标志供 /api/health 读取。
每条消息用独立 DB 会话处理，异常只记日志、不让订阅线程崩溃。
"""
import json
import logging
import math
import os
import re
import threading
from datetime import datetime

import paho.mqtt.client as mqtt

from .beijing_time import now_beijing, now_beijing_iso
from .database import new_session
from .models import (AlarmRecord, AttendanceRecord, ControlLog, ControlRule,
                     Device, FocusRecord, OccupancyRecord, SensorData)

logger = logging.getLogger("smart_classroom.mqtt")

MQTT_HOST = os.environ.get("MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "18883"))

TOPIC_SENSOR = "classroom/+/sensor/data"  # 通配订阅：网关发 101，冒烟测试用隔离房间 102
TOPIC_RESULT = "classroom/101/control/result"
TOPIC_ALARM = "classroom/101/alarm"
TOPIC_ATTENDANCE = "classroom/101/attendance"
TOPIC_OCCUPANCY = "classroom/101/occupancy"
TOPIC_FOCUS = "classroom/101/focus"
TOPIC_RULE_CONFIG = "classroom/101/rule/config"
TOPIC_CONTROL_CMD = "classroom/101/control/cmd"
TOPIC_SENSOR_OVERRIDE = "classroom/101/sensor/override"

_client = None
_lock = threading.Lock()
_started = False
broker_connected = False


def _now_iso():
    return now_beijing_iso()


_TS_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?"
    r"(Z|[+-]\d{2}:?\d{2})?$")


def _is_number(v) -> bool:
    """JSON 数值（bool 是 int 子类，必须排除；NaN/Infinity 不是合法读数）。"""
    return isinstance(v, (int, float)) and not isinstance(v, bool) \
        and math.isfinite(v)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _valid_ts(v) -> bool:
    return isinstance(v, str) and bool(_TS_RE.match(v)) and _parseable(v)


def _parseable(v: str) -> bool:
    try:
        datetime.fromisoformat(v.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _reject(topic: str, payload: dict, reason: str):
    """非法消息整条丢弃并记日志：不入库、不污染聚合、不杀订阅线程。"""
    logger.warning("MQTT 消息校验失败丢弃 %s（%s）: %r", topic, reason, payload)
    return None


def _minute_bucket(ts: str) -> str:
    """已校验的 ts -> YYYY-MM-DDTHH:MM。"""
    return ts[:10] + "T" + ts[11:16]


# ---------------------------------------------------------------- 入库处理
def _sync_sensor_devices(db, payload: dict):
    """同步传感器设备 state 与 updated_at（设备管理页“最近上报”列、大屏烟雾状态据此显示）。
    烟雾传感器 state 只用 on/off（大屏按 on 判断烟雾）；其余传感器 state 写最近读数简写。"""
    mapping = []
    temp, hum = payload.get("temperature"), payload.get("humidity")
    if temp is not None and hum is not None:
        mapping.append(("temp_humidity", f"{temp}℃/{hum}%"))
    elif temp is not None:
        mapping.append(("temp_humidity", f"{temp}℃"))
    if payload.get("light") is not None:
        mapping.append(("light_sensor", f"{payload['light']}lux"))
    if payload.get("co2") is not None:
        mapping.append(("co2_sensor", f"{payload['co2']}ppm"))
    if payload.get("occupancy") is not None:
        mapping.append(("pir_sensor", f"{payload['occupancy']}人"))
    if payload.get("smoke") is not None:
        mapping.append(("smoke_sensor", "on" if payload.get("smoke") else "off"))
    for code, state in mapping:
        dev = db.query(Device).filter(Device.code == code).first()
        if dev is not None:
            dev.state = state
            # 即使 state 未变（如烟雾持续 off），本次上报时间也要刷新
            dev.updated_at = now_beijing()


def _handle_sensor(payload: dict, topic_room: str = None):
    room = payload.get("room")
    if not isinstance(room, str) or not room \
            or (topic_room and room != topic_room):
        return _reject(TOPIC_SENSOR, payload, "room 与主题不一致")
    ts = payload.get("ts")
    if not _valid_ts(ts):
        return _reject(TOPIC_SENSOR, payload, "ts 非法")
    for key in ("temperature", "humidity", "light", "co2"):
        if not _is_number(payload.get(key)):
            return _reject(TOPIC_SENSOR, payload, f"{key} 非数值")
    if not _is_int(payload.get("occupancy")) or payload["occupancy"] < 0:
        return _reject(TOPIC_SENSOR, payload, "occupancy 非非负整数")
    if not isinstance(payload.get("smoke"), bool):
        return _reject(TOPIC_SENSOR, payload, "smoke 非布尔")
    if "replayed" in payload and not isinstance(payload["replayed"], bool):
        return _reject(TOPIC_SENSOR, payload, "replayed 非布尔")
    minute = _minute_bucket(ts)
    replayed = bool(payload.get("replayed"))
    db = new_session()
    try:
        row = (db.query(SensorData)
               .filter(SensorData.room == room, SensorData.minute_ts == minute)
               .first())
        if row is None:
            row = SensorData(room=room, minute_ts=minute, sample_count=0)
            db.add(row)
            db.flush()
        n = row.sample_count or 0
        for key, col_prefix in (("temperature", "temp"), ("humidity", "hum"),
                                ("light", "light"), ("co2", "co2")):
            v = float(payload[key])
            avg = getattr(row, f"{col_prefix}_avg")
            mn = getattr(row, f"{col_prefix}_min")
            mx = getattr(row, f"{col_prefix}_max")
            setattr(row, f"{col_prefix}_avg", v if avg is None else (avg * n + v) / (n + 1))
            setattr(row, f"{col_prefix}_min", v if mn is None else min(mn, v))
            setattr(row, f"{col_prefix}_max", v if mx is None else max(mx, v))
        row.sample_count = n + 1
        if replayed:
            row.replayed_count = (row.replayed_count or 0) + 1
            if "replayed=true" not in (row.note or ""):
                row.note = ((row.note or "") + "；" if row.note else "") + "含补传数据 replayed=true"
        _sync_sensor_devices(db, payload)
        db.commit()
        # 人数变化时记一条 occupancy_record（replayed 数据同样记人数变化，
        # 但不重复计入“实时”统计口径——实时口径以 sensor_data.sample_count 为准，
        # 补传样本数见 replayed_count；见备注字段）。
        if "occupancy" in payload and payload.get("occupancy") is not None:
            _record_occupancy(db, room, int(payload["occupancy"]), ts, "sensor")
    except Exception:
        db.rollback()
        logger.exception("sensor/data 入库失败: %s", payload)
    finally:
        db.close()


def _record_occupancy(db, room: str, occupancy: int, ts: str, source: str):
    """人数变化才记一条；不变不重复写。"""
    last = (db.query(OccupancyRecord)
            .filter(OccupancyRecord.room == room)
            .order_by(OccupancyRecord.id.desc()).first())
    if last is not None and last.occupancy == occupancy:
        return
    db.add(OccupancyRecord(room=room, occupancy=occupancy, ts=ts, source=source))
    db.commit()


def _handle_alarm(payload: dict, topic_room: str = None):
    if payload.get("level") not in ("info", "warning", "critical") \
            or not isinstance(payload.get("type"), str) \
            or not payload["type"] \
            or not isinstance(payload.get("message"), str) \
            or not (payload.get("value") is None
                    or _is_number(payload.get("value"))) \
            or not _valid_ts(payload.get("ts")) \
            or payload.get("room", topic_room or "101") != (topic_room or "101"):
        return _reject(TOPIC_ALARM, payload, "字段非法")
    db = new_session()
    try:
        db.add(AlarmRecord(
            room=topic_room or "101",
            level=payload["level"],
            type=payload["type"],
            message=payload["message"],
            value=payload.get("value"),
            ts=payload["ts"],
            ack=False,
        ))
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("alarm 入库失败: %s", payload)
    finally:
        db.close()


def _handle_control_result(payload: dict, topic_room: str = None):
    if not isinstance(payload.get("device"), str) or not payload["device"] \
            or payload.get("action") not in ("on", "off", "set") \
            or not isinstance(payload.get("success"), bool) \
            or not isinstance(payload.get("source", "rule"), str) \
            or not (payload.get("rule_id") is None
                    or _is_int(payload.get("rule_id"))) \
            or not isinstance(payload.get("params") or {}, dict) \
            or not _valid_ts(payload.get("ts")):
        return _reject(TOPIC_RESULT, payload, "字段非法")
    db = new_session()
    try:
        # 按 device 匹配最近一条 pending 日志（手动控制/情景下发建的日志）
        log = (db.query(ControlLog)
               .filter(ControlLog.device == payload.get("device"),
                       ControlLog.status == "pending")
               .order_by(ControlLog.id.desc()).first())
        success = payload["success"]
        result_ts = payload["ts"]
        if log is None:
            # 规则触发的执行没有预先建的 pending 日志：直接记一条已完成的日志，
            # 否则规则执行在平台侧既无日志、设备状态也不更新。
            log = ControlLog(device=payload.get("device"),
                             action=payload.get("action", "on"),
                             params=json.dumps(payload.get("params") or {},
                                             ensure_ascii=False),
                             source=payload.get("source", "rule"),
                             rule_id=payload.get("rule_id"),
                             status="done" if success else "failed",
                             ts=result_ts, result_ts=result_ts)
            db.add(log)
        else:
            log.status = "done" if success else "failed"
            log.result_ts = result_ts
        # 同步执行器设备 state（大屏执行器状态与设备管理页据此显示；set 动作即开机）
        dev = db.query(Device).filter(Device.code == payload.get("device")).first()
        if dev is not None:
            action = payload.get("action")
            if action == "on" or action == "set":
                dev.state = "on"
            elif action == "off":
                dev.state = "off"
            dev.updated_at = now_beijing()
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("control/result 处理失败: %s", payload)
    finally:
        db.close()


def _handle_attendance(payload: dict, topic_room: str = None):
    if not isinstance(payload.get("student_label"), str) \
            or not payload["student_label"] \
            or payload.get("result") not in ("matched", "failed", "manual") \
            or not (payload.get("confidence") is None
                    or (_is_number(payload.get("confidence"))
                        and 0 <= payload["confidence"] <= 1)) \
            or not _valid_ts(payload.get("ts")):
        return _reject(TOPIC_ATTENDANCE, payload, "字段非法")
    ts = payload["ts"]
    db = new_session()
    try:
        db.add(AttendanceRecord(
            student_label=payload["student_label"],
            result=payload["result"],
            confidence=payload.get("confidence"),
            source="mqtt",
            date=ts[:10],
            ts=ts,
        ))
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("attendance 入库失败: %s", payload)
    finally:
        db.close()


def _handle_focus(payload: dict, topic_room: str = None):
    """专注度模拟分入库（UC09，网关每分钟发布一次）。"""
    if not _is_number(payload.get("focus_score")) \
            or not 0 <= payload["focus_score"] <= 1 \
            or payload.get("room", topic_room or "101") != (topic_room or "101") \
            or not isinstance(payload.get("student_label", ""), str) \
            or not isinstance(payload.get("note", ""), str) \
            or not _valid_ts(payload.get("ts")):
        return _reject(TOPIC_FOCUS, payload, "字段非法")
    db = new_session()
    try:
        db.add(FocusRecord(
            room=topic_room or "101",
            student_label=payload.get("student_label", ""),
            focus_score=float(payload["focus_score"]),
            ts=payload["ts"],
            note=payload.get("note", ""),
        ))
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("focus 入库失败: %s", payload)
    finally:
        db.close()


def _handle_occupancy(payload: dict, topic_room: str = None):
    if not _is_int(payload.get("occupancy")) or payload["occupancy"] < 0 \
            or payload.get("room", topic_room or "101") != (topic_room or "101") \
            or not _valid_ts(payload.get("ts")):
        return _reject(TOPIC_OCCUPANCY, payload, "字段非法")
    room = topic_room or "101"
    ts = payload["ts"]
    db = new_session()
    try:
        _record_occupancy(db, room, int(payload["occupancy"]), ts, "occupancy")
    except Exception:
        db.rollback()
        logger.exception("occupancy 入库失败: %s", payload)
    finally:
        db.close()


_HANDLERS = {
    TOPIC_SENSOR: _handle_sensor,
    TOPIC_RESULT: _handle_control_result,
    TOPIC_ALARM: _handle_alarm,
    TOPIC_ATTENDANCE: _handle_attendance,
    TOPIC_OCCUPANCY: _handle_occupancy,
    TOPIC_FOCUS: _handle_focus,
}


# ---------------------------------------------------------------- 发布
def publish(topic: str, payload: dict) -> bool:
    """线程安全发布；未连接时返回 False（调用方记日志，不抛错）。"""
    if _client is None:
        logger.warning("MQTT 未初始化，丢弃发布 %s", topic)
        return False
    with _lock:
        info = _client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1)
    try:
        info.wait_for_publish(timeout=5)
    except Exception:
        logger.warning("MQTT 发布超时 %s", topic)
        return False
    return info.is_published()


def publish_all_rules() -> bool:
    """全量规则同步到 classroom/101/rule/config。"""
    db = new_session()
    try:
        rules = [r.to_dict() for r in db.query(ControlRule).order_by(ControlRule.id).all()]
    finally:
        db.close()
    ok = publish(TOPIC_RULE_CONFIG, {"rules": rules, "ts": _now_iso()})
    logger.info("发布全量规则 %d 条 -> %s", len(rules), ok)
    return ok


def publish_control(device: str, action: str, params: dict, source: str = "manual",
                    rule_id=None) -> bool:
    return publish(TOPIC_CONTROL_CMD, {
        "device": device, "action": action, "params": params or {},
        "source": source, "rule_id": rule_id, "ts": _now_iso(),
    })


# ---------------------------------------------------------------- 客户端
def _on_connect(client, userdata, flags, reason_code, properties=None):
    global broker_connected
    if reason_code == 0:
        broker_connected = True
        logger.info("MQTT 已连接 %s:%d", MQTT_HOST, MQTT_PORT)
        for topic in _HANDLERS:
            client.subscribe(topic, qos=1)
        # 启动时发布一次全量规则
        threading.Thread(target=publish_all_rules, daemon=True).start()
    else:
        broker_connected = False
        logger.warning("MQTT 连接失败 reason_code=%s", reason_code)


def _on_disconnect(client, userdata, flags, reason_code, properties=None):
    global broker_connected
    broker_connected = False
    logger.warning("MQTT 断开 reason_code=%s，自动重连中", reason_code)


def _topic_match(sub: str, topic: str) -> bool:
    """MQTT 单层通配 + 匹配（只支持 +，够用；通配订阅时按原主题无法精确查表）。"""
    sp, tp = sub.split("/"), topic.split("/")
    if len(sp) != len(tp):
        return False
    return all(s == "+" or s == t for s, t in zip(sp, tp))


def _on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode("utf-8"))
    except Exception:
        logger.warning("MQTT 消息非 JSON，丢弃 %s: %r", msg.topic, msg.payload[:200])
        return
    if not isinstance(payload, dict):
        logger.warning("MQTT 消息非 JSON 对象，丢弃 %s: %r",
                       msg.topic, msg.payload[:200])
        return
    handler = _HANDLERS.get(msg.topic)
    if handler is None:
        for sub, h in _HANDLERS.items():
            if _topic_match(sub, msg.topic):
                handler = h
                break
    if handler:
        parts = msg.topic.split("/")
        topic_room = parts[1] if len(parts) > 1 else None
        try:
            handler(payload, topic_room)
        except Exception:
            # 单条坏消息绝不能杀掉 paho 网络线程（否则后续全部停收）
            logger.exception("MQTT 消息处理异常 %s: %r", msg.topic, payload)


def start_mqtt():
    """启动后台订阅线程（幂等）。paho loop_start() 自带后台线程。"""
    global _client, _started
    if _started:
        return _client
    _started = True
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.on_connect = _on_connect
    client.on_disconnect = _on_disconnect
    client.on_message = _on_message
    _client = client
    try:
        client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=60)
    except Exception:
        logger.exception("MQTT connect_async 失败（broker 可能未启动，稍后重连）")
    client.loop_start()
    logger.info("MQTT 订阅线程已启动")
    return client


def publish_sensor_override(metric, value=None, reset=False, source="manual") -> bool:
    """把演示设定下发给网关 SensorSim；不直接改数据库或前端显示。"""
    payload = {"metric": metric, "reset": bool(reset),
               "source": source, "ts": _now_iso()}
    if not reset:
        payload["value"] = value
    return publish(TOPIC_SENSOR_OVERRIDE, payload)
