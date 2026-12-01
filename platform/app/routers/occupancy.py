"""人数：GET /api/occupancy/latest?room=101"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..auth import get_current_user
from ..database import get_db
from ..models import OccupancyRecord
from ..schemas import ok

router = APIRouter(prefix="/api/occupancy", tags=["occupancy"],
                   dependencies=[Depends(get_current_user)])


@router.get("/latest")
def latest(room: str = Query("101"), db: Session = Depends(get_db)):
    r = (db.query(OccupancyRecord).filter(OccupancyRecord.room == room)
         .order_by(OccupancyRecord.id.desc()).first())
    if r is None:
        return ok({"room": room, "occupancy": 0, "ts": None})
    return ok({"room": r.room, "occupancy": r.occupancy, "ts": r.ts})
