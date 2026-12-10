"""登录校验与 token 校验依赖。

原型级校验：token 格式 demo-<role>-<username>，解析 role/username 后核对用户存在且角色与库中一致。
仍无签名，生产必须改 JWT（签发+验签+过期）。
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


def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(bearer),
                     db: Session = Depends(get_db)):
    if credentials is None or not credentials.credentials:
        raise HTTPException(status_code=401, detail="missing token")
    try:
        role, username = parse_token(credentials.credentials)
    except ValueError:
        raise HTTPException(status_code=401, detail="invalid token")
    # 原型 token 无签名，至少核对用户存在且角色与库中一致，拒绝伪造账号/提权。
    user = db.query(SysUser).filter(SysUser.username == username).first()
    if user is None or user.role != role:
        raise HTTPException(status_code=401, detail="invalid token")
    return {"role": role, "username": username}


def require_role(*roles: str):
    """角色门控依赖：先过 get_current_user（未登录 401），角色不符 403。

    角色分工按实验一需求规格说明书：学生只读；教师做课堂操作（确认告警、
    手动补签、情景模式、手动控制）；管理员在教师操作之外另管设备增删改与
    规则增删改（含启用/停用）。GET 只读接口只要求登录，不挂角色校验。
    token 仍是 demo- 前缀的原型级实现，不改 token 机制。
    """

    def checker(user: dict = Depends(get_current_user)):
        if user["role"] not in roles:
            raise HTTPException(
                status_code=403,
                detail="无权操作：需要角色 " + "/".join(roles),
            )
        return user

    return checker
