"""DB 연결 설정, 공통 Base, 요청별 세션(get_db)"""
from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import get_settings

_settings = get_settings()

# SQLite 다중 스레드 허용 (FastAPI용)
_connect_args = {"check_same_thread": False} if _settings.database_url.startswith("sqlite") else {}

engine = create_engine(_settings.database_url, connect_args=_connect_args)
if _settings.database_url.startswith("sqlite"):
    # SQLite는 외래키 검사가 기본으로 꺼져 있어서 연결마다 켬 (없는 팟·회원 번호 저장 방지)
    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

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
