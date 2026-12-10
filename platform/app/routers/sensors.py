"""传感器：分钟级聚合查询与演示手动设定下发。"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from .. import mqtt_sub
from ..auth import get_current_user, require_role
from ..database import get_db
from ..models import ControlLog, SensorData
from ..beijing_time import now_beijing_iso
from ..schemas import SensorOverrideRequest, ok

router = APIRouter(prefix="/api/sensor", tags=["sensors"],
                   dependencies=[Depends(get_current_user)])


def _out(r: SensorData):
    return {"room": r.room, "minute_ts": r.minute_ts,
            "temperature": {"avg": r.temp_avg, "min": r.temp_min, "max": r.temp_max},
            "humidity": {"avg": r.hum_avg, "min": r.hum_min, "max": r.hum_max},
            "light": {"avg": r.light_avg, "min": r.light_min, "max": r.light_max},
            "co2": {"avg": r.co2_avg, "min": r.co2_min, "max": r.co2_max},
            "sample_count": r.sample_count, "replayed_count": r.replayed_count,
            "note": r.note or ""}


@router.get("/latest")
def latest(room: str = Query("101"), db: Session = Depends(get_db)):
    r = (db.query(SensorData).filter(SensorData.room == room)
         .order_by(SensorData.minute_ts.desc()).first())
    if r is None:
        return ok(None)
    return ok(_out(r))


@router.get("/history")
def history(room: str = Query("101"), minutes: int = Query(60, ge=1, le=1440),
            db: Session = Depends(get_db)):
    rows = (db.query(SensorData).filter(SensorData.room == room)
            .order_by(SensorData.minute_ts.desc()).limit(minutes).all())
    return ok([_out(r) for r in reversed(rows)])


@router.post("/override")
def sensor_override(body: SensorOverrideRequest, db: Session = Depends(get_db),
                    user: dict = Depends(require_role("teacher", "admin"))):
    """教师/管理员设定模拟传感器状态；学生 403。

    只经 MQTT 下发到网关，下一帧读数仍走规则引擎、MQTT 上报与入库链路。
    metric 为空且 reset=true 表示全部恢复自动。
    """
    published = mqtt_sub.publish_sensor_override(
        body.metric, body.value, reset=body.reset, source=user["role"])
    # 设定请求本身落库留痕；传感器新值随后由网关下一帧上报并进入分钟聚合。
    import json as _json
    ts = now_beijing_iso()
    log = ControlLog(
        device=body.metric or "all_sensors",
        action="reset" if body.reset else "set",
        params=_json.dumps({"value": body.value, "reset": body.reset},
                            ensure_ascii=False),
        source="sensor_override", rule_id=None,
        status="done" if published else "failed", ts=ts, result_ts=ts)
    db.add(log)
    db.commit()
    db.refresh(log)
    return ok({"metric": body.metric, "value": body.value,
               "reset": body.reset, "published": published,
               "log_id": log.id})
