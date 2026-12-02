"""规则 CRUD：改规则（增删改、启用开关）后必须向 classroom/101/rule/config
发布全量规则 JSON（见 mqtt_sub.publish_all_rules）。"""
import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import mqtt_sub
from ..auth import get_current_user, require_role
from ..database import get_db
from ..models import ControlRule
from ..schemas import RuleCreate, RuleUpdate, ok

router = APIRouter(prefix="/api/rules", tags=["rules"],
                   dependencies=[Depends(get_current_user)])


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
                    actions=json.dumps([a.model_dump() for a in body.actions],
                                       ensure_ascii=False))
    db.add(r)
    db.commit()
    db.refresh(r)
    mqtt_sub.publish_all_rules()
    return ok(r.to_dict())


@router.patch("/{rule_id}")
def update_rule(rule_id: int, body: RuleUpdate, db: Session = Depends(get_db),
                user: dict = Depends(require_role("admin"))):
    r = db.query(ControlRule).filter(ControlRule.id == rule_id).first()
    if r is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    data = body.model_dump(exclude_unset=True)
    if "conditions" in data and data["conditions"] is not None:
        r.conditions = json.dumps(data.pop("conditions"), ensure_ascii=False)
    if "actions" in data and data["actions"] is not None:
        r.actions = json.dumps(data.pop("actions"), ensure_ascii=False)
    for k, v in data.items():
        setattr(r, k, v)
    db.commit()
    db.refresh(r)
    mqtt_sub.publish_all_rules()
    return ok(r.to_dict())


@router.delete("/{rule_id}")
def delete_rule(rule_id: int, db: Session = Depends(get_db),
                user: dict = Depends(require_role("admin"))):
    r = db.query(ControlRule).filter(ControlRule.id == rule_id).first()
    if r is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    db.delete(r)
    db.commit()
    mqtt_sub.publish_all_rules()
    return ok({"deleted": rule_id})
