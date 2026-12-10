"""手动控制：POST /api/control
经 MQTT 发到 classroom/101/control/cmd（source=manual），写 control_log 一条
status=pending，返回 log id；执行结果由 mqtt_sub 收到 control/result 后把
对应 log 置为 done/failed。
"""
import json

from ..beijing_time import now_beijing_iso

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import mqtt_sub
from ..auth import get_current_user, require_role
from ..database import get_db
from ..models import ControlLog, Device
from ..schemas import ControlRequest, ok

router = APIRouter(prefix="/api/control", tags=["control"],
                   dependencies=[Depends(get_current_user)])


@router.post("")
def control(body: ControlRequest, db: Session = Depends(get_db),
            user: dict = Depends(require_role("teacher", "admin"))):
    device = db.query(Device).filter(Device.code == body.device).first()
    if device is None or device.category != "actuator":
        raise HTTPException(status_code=400, detail="未知执行器设备")
    ts = now_beijing_iso()
    log = ControlLog(device=body.device, action=body.action,
                     params=json.dumps(body.params or {}, ensure_ascii=False),
                     source="manual", rule_id=None, status="pending", ts=ts)
    db.add(log)
    db.commit()
    db.refresh(log)
    published = mqtt_sub.publish_control(body.device, body.action,
                                         body.params or {}, source="manual")
    return ok({"log_id": log.id, "status": "pending",
               "published": published, "ts": ts})


@router.get("/logs")
def list_logs(limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)):
    """控制日志查询（前端/调试用，命令生命周期 Pending->Done/Failed 可见）。"""
    rows = (db.query(ControlLog).order_by(ControlLog.id.desc()).limit(limit).all())
    return ok([{"id": r.id, "device": r.device, "action": r.action,
                "params": json.loads(r.params or "{}"), "source": r.source,
                "rule_id": r.rule_id, "status": r.status, "ts": r.ts,
                "result_ts": r.result_ts} for r in rows])
