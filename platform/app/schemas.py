"""Pydantic 请求/响应模型。所有接口统一信封 {"code":0,"msg":"ok","data":...}。"""
from typing import Annotated, Any, List, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints, model_validator

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _RejectNullUpdate(BaseModel):
    """PATCH 模型：显式传 null 视为非法输入（422），不落到数据库触发 500。
    duration_s 允许 null 表示清除持续时间要求。"""

    @model_validator(mode='before')
    @classmethod
    def _reject_nulls(cls, data):
        if isinstance(data, dict):
            bad = [k for k, v in data.items() if v is None and k != 'duration_s']
            if bad:
                raise ValueError('字段不允许为 null: ' + ', '.join(bad))
        return data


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
    code: NonEmptyStr
    name: NonEmptyStr
    category: Literal["sensor", "actuator"] = "actuator"
    kind: NonEmptyStr
    room: NonEmptyStr = "101"
    status: Literal["online", "offline"] = "online"
    state: NonEmptyStr = "off"


class DeviceUpdate(_RejectNullUpdate):
    name: Optional[NonEmptyStr] = None
    category: Optional[Literal["sensor", "actuator"]] = None
    kind: Optional[NonEmptyStr] = None
    room: Optional[NonEmptyStr] = None
    status: Optional[Literal["online", "offline"]] = None
    state: Optional[NonEmptyStr] = None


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
    metric: NonEmptyStr
    operator: Literal[">", ">=", "<", "<=", "==", "!="]
    value: Any
    duration_s: Optional[int] = Field(default=None, ge=0)
    hysteresis: Optional[float] = Field(default=None, ge=0)  # 迟滞量（与阈值同单位），见 CONTRACT 迟滞口径


class RuleAction(BaseModel):
    device: NonEmptyStr
    action: Literal["on", "off", "set"]
    params: dict = Field(default_factory=dict)


class RuleCreate(BaseModel):
    name: NonEmptyStr
    enabled: bool = True
    level: Literal["info", "warning", "critical"] = "warning"
    conditions: List[RuleCondition] = Field(min_length=1)
    actions: List[RuleAction] = Field(min_length=1)
    duration_s: Optional[int] = Field(default=None, ge=0)
    grace_ticks: int = Field(default=0, ge=0)  # 计时中连续不满足的容错读数条数


class RuleUpdate(_RejectNullUpdate):
    name: Optional[NonEmptyStr] = None
    enabled: Optional[bool] = None
    level: Optional[Literal["info", "warning", "critical"]] = None
    conditions: Optional[List[RuleCondition]] = Field(default=None, min_length=1)
    actions: Optional[List[RuleAction]] = Field(default=None, min_length=1)
    duration_s: Optional[int] = Field(default=None, ge=0)
    grace_ticks: Optional[int] = Field(default=None, ge=0)


# ---- control ----
class ControlRequest(BaseModel):
    device: NonEmptyStr
    action: Literal["on", "off", "set"]
    params: dict = Field(default_factory=dict)


# ---- attendance ----
class AttendanceManualRequest(BaseModel):
    student_label: NonEmptyStr
    result: Literal["matched", "failed", "manual"] = "manual"
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)


# ---- scenes ----
class SceneOut(BaseModel):
    id: int
    name: str
    description: str = ""
    params: list
