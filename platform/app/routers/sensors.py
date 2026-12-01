"""传感器：GET /api/sensor/latest、GET /api/sensor/history（分钟级聚合）"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..auth import get_current_user
from ..database import get_db
from ..models import SensorData
from ..schemas import ok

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
