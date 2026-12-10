"""告警：GET /api/alarms?level=&unacked=、PATCH /api/alarms/{id}/ack"""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from ..beijing_time import now_beijing_iso
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_role
from ..database import get_db
from ..models import AlarmRecord
from ..schemas import ok

router = APIRouter(prefix="/api/alarms", tags=["alarms"],
                   dependencies=[Depends(get_current_user)])


def _out(a: AlarmRecord):
    return {"id": a.id, "room": a.room, "level": a.level, "type": a.type,
            "message": a.message, "value": a.value, "ts": a.ts,
            "ack": bool(a.ack), "ack_at": a.ack_at}


@router.get("")
def list_alarms(level: str = Query(None), unacked: str = Query(None),
                db: Session = Depends(get_db)):
    q = db.query(AlarmRecord)
    if level:
        q = q.filter(AlarmRecord.level == level)
    if unacked is not None and unacked.lower() in ("1", "true", "yes"):
        q = q.filter(AlarmRecord.ack.is_(False))
    return ok([_out(a) for a in q.order_by(AlarmRecord.id.desc()).limit(200).all()])


@router.patch("/{alarm_id}/ack")
def ack_alarm(alarm_id: Annotated[int, Path(le=9223372036854775807)], db: Session = Depends(get_db),
              user: dict = Depends(require_role("teacher", "admin"))):
    a = db.query(AlarmRecord).filter(AlarmRecord.id == alarm_id).first()
    if a is None:
        raise HTTPException(status_code=404, detail="告警不存在")
    a.ack = True
    a.ack_at = now_beijing_iso()
    db.commit()
    db.refresh(a)
    return ok(_out(a))
