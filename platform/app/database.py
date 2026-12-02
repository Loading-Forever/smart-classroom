"""数据库连接：SQLAlchemy engine / session。

原型用 SQLite 文件 platform/data/smart_classroom.db；
部署切 MySQL 8 时只需改环境变量 DATABASE_URL，例如：
    DATABASE_URL=mysql+pymysql://user:pw@host:3306/smart_classroom
（MySQL 驱动 pymysql 需另行安装，见部署说明；表结构与字段不变。）
"""
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_SQLITE = "sqlite:///" + os.path.join(_BASE_DIR, "data", "smart_classroom.db")

DATABASE_URL = os.environ.get("DATABASE_URL", _DEFAULT_SQLITE)

# SQLite 不会自动创建父目录：git archive 不带空目录，解压后 data/ 可能不存在，
# 首次启动会报 "unable to open database file"。先建好父目录（仅 sqlite 生效）。
if DATABASE_URL.startswith("sqlite"):
    _db_file = DATABASE_URL[len("sqlite:///"):]
    if _db_file != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(_db_file)), exist_ok=True)

_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=_connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    """FastAPI 依赖：每请求一个会话，用完关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def new_session():
    """MQTT 后台线程等非请求上下文使用：调用方负责 close()。"""
    return SessionLocal()
