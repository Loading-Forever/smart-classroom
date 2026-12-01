"""Pydantic 请求/响应模型。所有接口统一信封 {"code":0,"msg":"ok","data":...}。"""
from typing import Any, List, Optional

from pydantic import BaseModel, Field


class Envelope(BaseModel):
    code: int = 0
    msg: str = "ok"
    data: Any = None


def ok(data: Any = None):
    return {"code": 0, "msg": "ok", "data": data}


def err(code: int, msg: str):
    return {"code": code, "msg": msg, "data": None}


# ---- auth ----
class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    token: str
    role: str
    username: str


# ---- devices ----
class DeviceCreate(BaseModel):
    code: str
    name: str
    category: str = "actuator"  # sensor / actuator
    kind: str
    room: str = "101"
    status: str = "online"
    state: str = "off"


class DeviceUpdate(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    kind: Optional[str] = None
    room: Optional[str] = None
    status: Optional[str] = None
    state: Optional[str] = None


class DeviceOut(BaseModel):
    id: int
    code: str
    name: str
    category: str
    kind: str
    room: str
    status: str
    state: str


# ---- rules ----
class RuleCondition(BaseModel):
    metric: str
    operator: str
    value: Any
    duration_s: Optional[int] = None


class RuleAction(BaseModel):
    device: str
    action: str
    params: dict = Field(default_factory=dict)


class RuleCreate(BaseModel):
    name: str
    enabled: bool = True
    level: str = "warning"
    conditions: List[RuleCondition]
    actions: List[RuleAction]
    duration_s: Optional[int] = None


class RuleUpdate(BaseModel):
    name: Optional[str] = None
    enabled: Optional[bool] = None
    level: Optional[str] = None
    conditions: Optional[List[RuleCondition]] = None
    actions: Optional[List[RuleAction]] = None
    duration_s: Optional[int] = None


class RuleOut(BaseModel):
    id: int
    name: str
    enabled: bool
    level: str
    conditions: list
    actions: list
    duration_s: Optional[int] = None


# ---- control ----
class ControlRequest(BaseModel):
    device: str
    action: str  # on / off / set
    params: dict = Field(default_factory=dict)


# ---- attendance ----
class AttendanceManualRequest(BaseModel):
    student_label: str
    result: str = "matched"
    confidence: Optional[float] = None


# ---- scenes ----
class SceneOut(BaseModel):
    id: int
    name: str
    description: str = ""
    params: list
