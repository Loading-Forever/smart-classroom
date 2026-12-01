"""登录校验与 token 校验依赖。

原型级校验：token 格式 demo-<role>-<username>，校验只检查非空且以 "demo-"
开头，并从中解析 role/username。生产必须改 JWT（签发+验签+过期）。
"""
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .database import get_db
from .models import SysUser

bearer = HTTPBearer(auto_error=False)


def make_token(role: str, username: str) -> str:
    return f"demo-{role}-{username}"


def parse_token(token: str):
    """返回 (role, username)；格式不对抛 ValueError。"""
    if not token or not token.startswith("demo-"):
        raise ValueError("invalid token")
    parts = token.split("-", 2)
    if len(parts) != 3 or not parts[1] or not parts[2]:
        raise ValueError("invalid token")
    return parts[1], parts[2]


def verify_login(db: Session, username: str, password: str):
    """用户名+密码校验（原型：密码明文比对；生产须哈希比对）。"""
    user = db.query(SysUser).filter(SysUser.username == username).first()
    if user is None or user.password != password:
        return None
    return user


def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    if credentials is None or not credentials.credentials:
        raise HTTPException(status_code=401, detail="missing token")
    try:
        role, username = parse_token(credentials.credentials)
    except ValueError:
        raise HTTPException(status_code=401, detail="invalid token")
    return {"role": role, "username": username}
