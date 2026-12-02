"""设备 CRUD：GET/POST /api/devices，PATCH/DELETE /api/devices/{id}"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..auth import get_current_user, require_role
from ..database import get_db
from ..models import Device
from ..schemas import DeviceCreate, DeviceUpdate, ok

router = APIRouter(prefix="/api/devices", tags=["devices"],
                   dependencies=[Depends(get_current_user)])


def _out(d: Device):
    return {"id": d.id, "code": d.code, "name": d.name, "category": d.category,
            "kind": d.kind, "room": d.room, "status": d.status, "state": d.state,
            "updated_at": d.updated_at.isoformat(timespec="seconds") if d.updated_at else None}


@router.get("")
def list_devices(db: Session = Depends(get_db)):
    return ok([_out(d) for d in db.query(Device).order_by(Device.id).all()])


@router.post("")
def create_device(body: DeviceCreate, db: Session = Depends(get_db),
                  user: dict = Depends(require_role("admin"))):
    if db.query(Device).filter(Device.code == body.code).first():
        raise HTTPException(status_code=400, detail="device code 已存在")
    d = Device(**body.model_dump())
    db.add(d)
    db.commit()
    db.refresh(d)
    return ok(_out(d))


@router.patch("/{device_id}")
def update_device(device_id: int, body: DeviceUpdate, db: Session = Depends(get_db),
                  user: dict = Depends(require_role("admin"))):
    d = db.query(Device).filter(Device.id == device_id).first()
    if d is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(d, k, v)
    db.commit()
    db.refresh(d)
    return ok(_out(d))


@router.delete("/{device_id}")
def delete_device(device_id: int, db: Session = Depends(get_db),
                  user: dict = Depends(require_role("admin"))):
    d = db.query(Device).filter(Device.id == device_id).first()
    if d is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    db.delete(d)
    db.commit()
    return ok({"deleted": device_id})
