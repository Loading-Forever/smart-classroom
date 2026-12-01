"""POST /api/auth/login"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..auth import make_token, verify_login
from ..database import get_db
from ..schemas import LoginRequest, ok

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
def login(body: LoginRequest, db: Session = Depends(get_db)):
    user = verify_login(db, body.username, body.password)
    if user is None:
        return {"code": 401, "msg": "用户名或密码错误", "data": None}
    return ok({"token": make_token(user.role, user.username),
               "role": user.role, "username": user.username})
