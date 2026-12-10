"""设备 CRUD：GET/POST /api/devices，PATCH/DELETE /api/devices/{id}"""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.exc import IntegrityError, InvalidRequestError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError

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
    try:
        db.commit()
        db.refresh(d)
    except IntegrityError:
        # 并发同 code 创建：先查后插的竞态输家走唯一约束，仍应 400 而非 500。
        db.rollback()
        raise HTTPException(status_code=400, detail="device code 已存在")
    return ok(_out(d))


@router.patch("/{device_id}")
def update_device(device_id: Annotated[int, Path(le=9223372036854775807)], body: DeviceUpdate, db: Session = Depends(get_db),
                  user: dict = Depends(require_role("admin"))):
    d = db.query(Device).filter(Device.id == device_id).first()
    if d is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(d, k, v)
    try:
        db.commit()
        db.refresh(d)
    except (StaleDataError, ObjectDeletedError, InvalidRequestError):
        # 并发删除后本行已不存在：404 而非 500。
        db.rollback()
        raise HTTPException(status_code=404, detail="设备不存在")
    return ok(_out(d))


@router.delete("/{device_id}")
def delete_device(device_id: Annotated[int, Path(le=9223372036854775807)], db: Session = Depends(get_db),
                  user: dict = Depends(require_role("admin"))):
    # 原子删除按 rowcount 判定：并发重复删除只有一个 200，其余 404。
    deleted = (db.query(Device).filter(Device.id == device_id)
               .delete(synchronize_session=False))
    if not deleted:
        db.rollback()
        raise HTTPException(status_code=404, detail="设备不存在")
    db.commit()
    return ok({"deleted": device_id})
