"""规则 CRUD：改规则（增删改、启用开关）后必须向 classroom/101/rule/config
发布全量规则 JSON（见 mqtt_sub.publish_all_rules）。"""
import json

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError, StaleDataError

from .. import mqtt_sub
from ..auth import get_current_user, require_role
from ..database import get_db
from ..models import ControlRule
from ..schemas import RuleCreate, RuleUpdate, ok

router = APIRouter(prefix="/api/rules", tags=["rules"],
                   dependencies=[Depends(get_current_user)])


def _action_dict(a):
    """动作落库形态：默认的 when="trigger" 不写进 JSON，保持老规则/老响应的样子；
    只有复位动作（when="reset"）才显式带上，避免给前端和网关塞无意义字段。"""
    d = a if isinstance(a, dict) else a.model_dump()
    d = dict(d)
    if d.get("when") == "trigger":
        d.pop("when", None)
    return d


@router.get("")
def list_rules(db: Session = Depends(get_db)):
    return ok([r.to_dict() for r in db.query(ControlRule).order_by(ControlRule.id).all()])


@router.post("")
def create_rule(body: RuleCreate, db: Session = Depends(get_db),
                user: dict = Depends(require_role("admin"))):
    r = ControlRule(name=body.name, enabled=body.enabled, level=body.level,
                    duration_s=body.duration_s, grace_ticks=body.grace_ticks or 0,
                    conditions=json.dumps([c.model_dump() for c in body.conditions],
                                          ensure_ascii=False),
                    actions=json.dumps([_action_dict(a) for a in body.actions],
                                       ensure_ascii=False))
    db.add(r)
    db.commit()
    db.refresh(r)
    mqtt_sub.publish_all_rules()
    return ok(r.to_dict())


@router.patch("/{rule_id}")
def update_rule(rule_id: Annotated[int, Path(le=9223372036854775807)], body: RuleUpdate, db: Session = Depends(get_db),
                user: dict = Depends(require_role("admin"))):
    r = db.query(ControlRule).filter(ControlRule.id == rule_id).first()
    if r is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    data = body.model_dump(exclude_unset=True)
    if "conditions" in data and data["conditions"] is not None:
        r.conditions = json.dumps(data.pop("conditions"), ensure_ascii=False)
    if "actions" in data and data["actions"] is not None:
        r.actions = json.dumps([_action_dict(a) for a in data.pop("actions")],
                               ensure_ascii=False)
    for k, v in data.items():
        setattr(r, k, v)
    try:
        db.commit()
        db.refresh(r)
    except (StaleDataError, ObjectDeletedError, InvalidRequestError):
        # 并发删除后本行已不存在：404 而非 500。
        db.rollback()
        raise HTTPException(status_code=404, detail="规则不存在")
    mqtt_sub.publish_all_rules()
    return ok(r.to_dict())


@router.delete("/{rule_id}")
def delete_rule(rule_id: Annotated[int, Path(le=9223372036854775807)], db: Session = Depends(get_db),
                user: dict = Depends(require_role("admin"))):
    # 原子删除按 rowcount 判定：并发重复删除只有一个 200，其余 404。
    deleted = (db.query(ControlRule).filter(ControlRule.id == rule_id)
               .delete(synchronize_session=False))
    if not deleted:
        db.rollback()
        raise HTTPException(status_code=404, detail="规则不存在")
    db.commit()
    mqtt_sub.publish_all_rules()
    return ok({"deleted": rule_id})
