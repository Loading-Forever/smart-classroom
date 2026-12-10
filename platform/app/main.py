"""FastAPI 入口。启动：cd platform && uvicorn app.main:app --host 127.0.0.1 --port 8000

startup 时：建表 -> 种子数据（幂等）-> 启动 MQTT 订阅线程。
"""
import logging
import math
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import mqtt_sub
from .database import Base, engine
from .routers import alarms, attendance, auth, control, devices, focus, occupancy, rules, scenes, sensors
from .schemas import ok
from .seed import seed

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("smart_classroom")

START_TIME = time.time()

app = FastAPI(title="智慧教室平台后端", version="0.1.0")


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """所有 HTTP 错误统一走信封格式（前端 api.js 按 code!=0 抛错）。"""
    return JSONResponse(status_code=exc.status_code,
                        content={"code": exc.status_code, "msg": str(exc.detail), "data": None})


def _sanitize_non_finite(value):
    """422 detail 会回显原始 input；其中 NaN/Infinity 无法 JSON 序列化，
    不处理会让本应 422 的请求变成 500，故转成字符串。"""
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {k: _sanitize_non_finite(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_non_finite(v) for v in value]
    return value


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422,
                        content={"detail": _sanitize_non_finite(
                            jsonable_encoder(exc.errors()))})


@app.on_event("startup")
def startup():
    Base.metadata.create_all(bind=engine)
    seed()
    logger.info("建表 + 种子数据完成")
    mqtt_sub.start_mqtt()


@app.get("/api/health")
def health():
    db_ok = "ok"
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1")
    except Exception:
        db_ok = "error"
        logger.exception("health DB 检查失败")
    return ok({"broker_connected": mqtt_sub.broker_connected,
               "db": db_ok,
               "uptime_s": int(time.time() - START_TIME)})


app.include_router(auth.router)
app.include_router(sensors.router)
app.include_router(devices.router)
app.include_router(rules.router)
app.include_router(control.router)
app.include_router(alarms.router)
app.include_router(attendance.router)
app.include_router(occupancy.router)
app.include_router(scenes.router)
app.include_router(focus.router)
