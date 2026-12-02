"""DB 연결 설정과 공통 Base. 세션(get_db)은 4단계 전에 의존성으로 연결해요."""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import get_settings

_settings = get_settings()

# SQLite는 기본적으로 한 스레드에서만 쓸 수 있어서, FastAPI용으로 옵션을 켜요.
_connect_args = {"check_same_thread": False} if _settings.database_url.startswith("sqlite") else {}

engine = create_engine(_settings.database_url, connect_args=_connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    """모든 모델이 상속받는 부모 클래스."""


def get_db():
    """요청마다 DB 세션을 하나 열고, 끝나면 반드시 닫아요."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
