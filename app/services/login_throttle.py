"""로그인 실패 횟수 제한. (이메일, IP) 조합마다 최근 10분 안에 5번 틀리면 잠깐 막아요.
이메일만으로 막으면 남의 계정을 일부러 잠가 버릴 수 있어서 IP도 함께 봐요."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import LoginFailure

MAX_FAILURES = 5
WINDOW = timedelta(minutes=10)


def _since() -> datetime:
    return datetime.now(timezone.utc) - WINDOW


def is_locked(db: Session, email: str, ip: str) -> bool:
    count = db.scalar(
        select(func.count())
        .select_from(LoginFailure)
        .where(LoginFailure.email == email, LoginFailure.ip == ip, LoginFailure.created_at >= _since())
    )
    return count >= MAX_FAILURES


def record_failure(db: Session, email: str, ip: str) -> None:
    db.execute(delete(LoginFailure).where(LoginFailure.created_at < _since()))  # 오래된 기록 정리
    db.add(LoginFailure(email=email, ip=ip))
    db.commit()


def clear(db: Session, email: str, ip: str) -> None:
    db.execute(delete(LoginFailure).where(LoginFailure.email == email, LoginFailure.ip == ip))
    db.commit()
