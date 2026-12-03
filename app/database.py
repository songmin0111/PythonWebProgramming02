"""DB 연결 설정, 공통 Base, 요청별 세션(get_db)"""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import get_settings

_settings = get_settings()

# SQLite 다중 스레드 허용 (FastAPI용)
_connect_args = {"check_same_thread": False} if _settings.database_url.startswith("sqlite") else {}

engine = create_engine(_settings.database_url, connect_args=_connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    """모든 모델의 부모 클래스"""


def get_db():
    """요청마다 DB 세션 생성, 종료 시 닫기"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
