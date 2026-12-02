"""考勤：GET /api/attendance?date=、POST /api/attendance/manual（教师手动补签）。"""
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_role
from ..database import get_db
from ..models import AttendanceRecord
from ..schemas import AttendanceManualRequest, ok

router = APIRouter(prefix="/api/attendance", tags=["attendance"],
                   dependencies=[Depends(get_current_user)])


@router.get("")
def list_attendance(date: str = Query(None), db: Session = Depends(get_db)):
    q = db.query(AttendanceRecord)
    if date:
        q = q.filter(AttendanceRecord.date == date)
    rows = q.order_by(AttendanceRecord.id.desc()).limit(200).all()
    return ok([{"id": r.id, "student_label": r.student_label, "result": r.result,
                "confidence": r.confidence, "source": r.source,
                "date": r.date, "ts": r.ts} for r in rows])


@router.post("/manual")
def manual_attendance(body: AttendanceManualRequest, db: Session = Depends(get_db),
                      user: dict = Depends(require_role("teacher", "admin"))):
    ts = datetime.now().isoformat(timespec="seconds")
    r = AttendanceRecord(student_label=body.student_label, result=body.result,
                         confidence=body.confidence, source="manual",
                         date=ts[:10], ts=ts)
    db.add(r)
    db.commit()
    db.refresh(r)
    return ok({"id": r.id, "student_label": r.student_label, "result": r.result,
               "confidence": r.confidence, "source": "manual",
               "date": r.date, "ts": r.ts})
