"""세션 발급·조회·삭제 (쿠키에 토큰, DB에 토큰 해시만 저장)"""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.timeutil import as_utc
from app.models import User, UserSession

SESSION_COOKIE = "dukpot_session"
SESSION_TTL = timedelta(days=7)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User) -> str:
    """새 세션 생성 후 쿠키용 토큰 반환 (예측 불가능한 256비트 난수)"""
    token = secrets.token_urlsafe(32)
    db.add(
        UserSession(
            token_hash=_hash(token),
            user_id=user.id,
            expires_at=datetime.now(timezone.utc) + SESSION_TTL,
        )
    )
    db.commit()
    return token


def get_user_by_token(db: Session, token: str | None) -> User | None:
    if not token:
        return None
    row = db.scalar(select(UserSession).where(UserSession.token_hash == _hash(token)))
    if row is None:
        return None
    if as_utc(row.expires_at) <= datetime.now(timezone.utc):
        db.delete(row)  # 만료 세션 정리
        db.commit()
        return None
    return db.get(User, row.user_id)


def delete_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(UserSession).where(UserSession.token_hash == _hash(token)))
        db.commit()
