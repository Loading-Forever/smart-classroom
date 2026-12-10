"""Pydantic 请求/响应模型。所有接口统一信封 {"code":0,"msg":"ok","data":...}。"""
import math
from typing import Annotated, Any, List, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
# 与 models.py 列长对齐：SQLite 不强制 VARCHAR(n)，超长须在 schema 层拒绝，
# 否则换 MySQL 等严格库时会在落库阶段 500。登录字段不设上限（超长走 401 信封）。
Str16 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
Str64 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Str128 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
# Integer 列按 32 位上限收口，避免超大整数落库溢出 500。
BoundedInt = Annotated[int, Field(ge=0, le=2147483647)]


def _reject_non_finite(value, depth=0):
    """递归拒绝 NaN/Infinity：JSON 标准不允许，落库后会毒化后续列表接口的序列化。"""
    if depth > 100:
        raise ValueError("嵌套层级过深")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("数值必须是有限数")
    if isinstance(value, dict):
        for v in value.values():
            _reject_non_finite(v, depth + 1)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _reject_non_finite(v, depth + 1)
    return value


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
    code: Str64
    name: Str64
    category: Literal["sensor", "actuator"] = "actuator"
    kind: Str64
    room: Str16 = "101"
    status: Literal["online", "offline"] = "online"
    state: Str64 = "off"


class DeviceUpdate(_RejectNullUpdate):
    name: Optional[Str64] = None
    category: Optional[Literal["sensor", "actuator"]] = None
    kind: Optional[Str64] = None
    room: Optional[Str16] = None
    status: Optional[Literal["online", "offline"]] = None
    state: Optional[Str64] = None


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
    metric: Str64
    operator: Literal[">", ">=", "<", "<=", "==", "!="]
    value: Any
    duration_s: Optional[BoundedInt] = None
    hysteresis: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)  # 迟滞量（与阈值同单位），见 CONTRACT 迟滞口径

    @field_validator("value")
    @classmethod
    def _finite_value(cls, v):
        return _reject_non_finite(v)


class RuleAction(BaseModel):
    device: Str64
    action: Literal["on", "off", "set"]
    params: dict = Field(default_factory=dict)
    # when="reset" 表示这是“复位动作”：规则条件离开迟滞带、状态复位时执行，
    # 用来把执行器带回待机态（如 CO2 回落到 <=950 关新风）。
    # 默认 trigger，老数据/老前端不带该字段，行为不变。
    when: Literal["trigger", "reset"] = "trigger"

    @field_validator("params")
    @classmethod
    def _finite_params(cls, v):
        return _reject_non_finite(v)


class RuleCreate(BaseModel):
    name: Str128
    enabled: bool = True
    level: Literal["info", "warning", "critical"] = "warning"
    conditions: List[RuleCondition] = Field(min_length=1)
    actions: List[RuleAction] = Field(min_length=1)
    duration_s: Optional[BoundedInt] = None
    grace_ticks: BoundedInt = 0  # 计时中连续不满足的容错读数条数


class RuleUpdate(_RejectNullUpdate):
    name: Optional[Str128] = None
    enabled: Optional[bool] = None
    level: Optional[Literal["info", "warning", "critical"]] = None
    conditions: Optional[List[RuleCondition]] = Field(default=None, min_length=1)
    actions: Optional[List[RuleAction]] = Field(default=None, min_length=1)
    duration_s: Optional[BoundedInt] = None
    grace_ticks: Optional[BoundedInt] = None


# ---- control ----
class ControlRequest(BaseModel):
    device: Str64
    action: Literal["on", "off", "set"]
    params: dict = Field(default_factory=dict)

    @field_validator("params")
    @classmethod
    def _finite_params(cls, v):
        return _reject_non_finite(v)


# ---- attendance ----
class AttendanceManualRequest(BaseModel):
    student_label: Str128
    result: Literal["matched", "failed", "manual"] = "manual"
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)


# ---- scenes ----
class SceneOut(BaseModel):
    id: int
    name: str
    description: str = ""
    params: list


# ---- sensor demo override ----
SENSOR_OVERRIDE_RANGES = {
    "temperature": (10.0, 35.0),
    "humidity": (0.0, 100.0),
    "light": (0.0, 2000.0),
    "co2": (400.0, 3000.0),
    "occupancy": (0, 60),
}


class SensorOverrideRequest(BaseModel):
    """演示手动设定传感器模拟值；reset=true 时恢复自动模拟。"""

    metric: Optional[Literal[
        "temperature", "humidity", "light", "co2", "occupancy", "smoke"]] = None
    value: Any = None
    reset: bool = False

    @model_validator(mode="after")
    def _validate_value(self):
        if self.reset:
            if self.value is not None:
                raise ValueError("恢复自动时不能同时传 value")
            return self
        if self.metric is None:
            raise ValueError("metric 必填")
        if self.metric == "smoke":
            if not isinstance(self.value, bool):
                raise ValueError("smoke 必须是布尔值")
            return self
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise ValueError(f"{self.metric} 必须是数值")
        if not math.isfinite(self.value):
            raise ValueError(f"{self.metric} 必须是有限数")
        lo, hi = SENSOR_OVERRIDE_RANGES[self.metric]
        if not lo <= self.value <= hi:
            raise ValueError(f"{self.metric} 必须在 {lo} 到 {hi} 之间")
        if self.metric == "occupancy":
            if int(self.value) != self.value:
                raise ValueError("occupancy 必须是整数")
            self.value = int(self.value)
        else:
            self.value = float(self.value)
        return self
