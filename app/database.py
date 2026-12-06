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


def migrate_sqlite_schema() -> None:
    """기존 SQLite DB에 남아 있는 옛 스키마 제약(pots.recruited_at NOT NULL)을 보정"""
    if not _settings.database_url.startswith("sqlite"):
        return

    raw_conn = engine.raw_connection()
    try:
        cursor = raw_conn.cursor()
        cols = cursor.execute("PRAGMA table_info(pots)").fetchall()
        recruited_col = next((c for c in cols if c[1] == "recruited_at"), None)
        if recruited_col is None or recruited_col[3] == 0:
            return

        index_sqls = [
            row[0]
            for row in cursor.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='pots' AND sql IS NOT NULL"
            ).fetchall()
        ]
        col_names = ", ".join(c[1] for c in cols)

        raw_conn.commit()
        cursor.execute("PRAGMA foreign_keys=OFF")
        cursor.execute("BEGIN")
        cursor.execute(
            """
            CREATE TABLE pots__new (
                id INTEGER NOT NULL,
                host_id INTEGER NOT NULL,
                title VARCHAR(100) NOT NULL,
                description VARCHAR(200) NOT NULL,
                category VARCHAR(20) NOT NULL,
                site_name VARCHAR(50) NOT NULL,
                goal_amount INTEGER NOT NULL,
                delivery_fee INTEGER NOT NULL,
                free_delivery_min INTEGER,
                pickup_place VARCHAR(100) NOT NULL,
                deadline DATETIME NOT NULL,
                status VARCHAR(20) NOT NULL,
                recruited_at DATETIME,
                ordered_at DATETIME,
                arrived_at DATETIME,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                PRIMARY KEY (id),
                FOREIGN KEY(host_id) REFERENCES users (id)
            )
            """
        )
        cursor.execute(f"INSERT INTO pots__new ({col_names}) SELECT {col_names} FROM pots")
        cursor.execute("DROP TABLE pots")
        cursor.execute("ALTER TABLE pots__new RENAME TO pots")
        for idx_sql in index_sqls:
            cursor.execute(idx_sql)
        raw_conn.commit()
    except Exception:
        raw_conn.rollback()
        raise
    finally:
        try:
            raw_conn.cursor().execute("PRAGMA foreign_keys=ON")
        finally:
            raw_conn.close()
