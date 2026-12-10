"""情景：GET /api/scenes、POST /api/scenes/{id}/apply（把情景的设备动作逐条经 MQTT 下发）。"""
import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path

from ..beijing_time import now_beijing_iso
from sqlalchemy.orm import Session

from .. import mqtt_sub
from ..auth import get_current_user, require_role
from ..database import get_db
from ..models import ControlLog, SceneMode
from ..schemas import ok

router = APIRouter(prefix="/api/scenes", tags=["scenes"],
                   dependencies=[Depends(get_current_user)])


@router.get("")
def list_scenes(db: Session = Depends(get_db)):
    return ok([s.to_dict() for s in db.query(SceneMode).order_by(SceneMode.id).all()])


@router.post("/{scene_id}/apply")
def apply_scene(scene_id: Annotated[int, Path(le=9223372036854775807)], db: Session = Depends(get_db),
                user: dict = Depends(require_role("teacher", "admin"))):
    s = db.query(SceneMode).filter(SceneMode.id == scene_id).first()
    if s is None:
        raise HTTPException(status_code=404, detail="情景不存在")
    actions = json.loads(s.params or "[]")
    ts = now_beijing_iso()
    log_ids = []
    for a in actions:
        log = ControlLog(device=a["device"], action=a["action"],
                         params=json.dumps(a.get("params") or {}, ensure_ascii=False),
                         source="scene", rule_id=None, status="pending", ts=ts)
        db.add(log)
        db.flush()
        log_ids.append(log.id)
        mqtt_sub.publish_control(a["device"], a["action"], a.get("params") or {},
                                 source="scene")
    db.commit()
    return ok({"scene_id": s.id, "scene": s.name, "log_ids": log_ids,
               "actions": len(actions)})
