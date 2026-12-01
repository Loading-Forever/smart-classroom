"""课堂专注度模拟分查询（UC09）。
数据由网关每分钟发布一次到 classroom/101/focus，平台入库 focus_record。"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..auth import get_current_user
from ..database import get_db
from ..models import FocusRecord
from ..schemas import ok

router = APIRouter(prefix="/api/focus", tags=["focus"],
                   dependencies=[Depends(get_current_user)])


def _out(r: FocusRecord):
    return {"id": r.id, "room": r.room, "student_label": r.student_label,
            "focus_score": r.focus_score, "ts": r.ts, "note": r.note or ""}


@router.get("/latest")
def latest(room: str = Query("101"), db: Session = Depends(get_db)):
    r = (db.query(FocusRecord).filter(FocusRecord.room == room)
         .order_by(FocusRecord.id.desc()).first())
    if r is None:
        return ok({"room": room, "focus_score": None, "ts": None, "note": ""})
    return ok(_out(r))


@router.get("/history")
def history(room: str = Query("101"), minutes: int = Query(60, ge=1, le=1440),
            db: Session = Depends(get_db)):
    rows = (db.query(FocusRecord).filter(FocusRecord.room == room)
            .order_by(FocusRecord.id.desc()).limit(200).all())
    return ok([_out(r) for r in reversed(rows)])
