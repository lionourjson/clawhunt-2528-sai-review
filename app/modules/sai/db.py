"""数据库会话管理，仅从环境变量读取连接配置。"""
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


def get_database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL environment variable is required")
    return url


def create_session_factory(database_url: str | None = None):
    url = (database_url or "").strip() or get_database_url()
    engine = create_engine(url, pool_pre_ping=True)
    return sessionmaker(engine, expire_on_commit=False)
