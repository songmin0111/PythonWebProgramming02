"""회원가입처럼 '규칙이 있는' 로직은 라우터가 아니라 여기에 둬요."""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password, verify_password
from app.models import SIGNUP_BONUS, LedgerEntry, LedgerType, User
from app.schemas.auth import SignupForm


class EmailAlreadyRegistered(Exception):
    pass


# 없는 이메일일 때도 똑같이 해시 검증을 한 번 하려고 쓰는 가짜 해시예요.
# (응답 시간 차이로 "가입된 이메일인지" 알아내는 것을 막아요)
_DUMMY_HASH = hash_password("dummy-password-for-timing")


def authenticate(db: Session, email: str, password: str) -> User | None:
    """이메일·비밀번호가 맞으면 User, 아니면 None. 실패 이유는 구분하지 않아요."""
    user = db.scalar(select(User).where(User.school_email == email.strip().lower()))
    if user is None:
        verify_password(password, _DUMMY_HASH)
        return None
    return user if verify_password(password, user.password_hash) else None


def signup(db: Session, data: SignupForm) -> User:
    """가입 + 100,000P 지급 + 원장(SIGNUP) 기록을 한 트랜잭션으로 처리해요.
    중간에 하나라도 실패하면 전부 취소(rollback)돼서 '돈만 생기고 기록 없음' 같은 일이 없어요."""
    if db.scalar(select(User.id).where(User.school_email == data.school_email)):
        raise EmailAlreadyRegistered
    try:
        user = User(
            school_email=data.school_email,
            password_hash=hash_password(data.password),
            nickname=data.nickname,
            dorm=data.dorm,
            balance=SIGNUP_BONUS,
        )
        db.add(user)
        db.flush()  # user.id를 얻어요 (아직 커밋 전)
        db.add(
            LedgerEntry(
                user_id=user.id,
                type=LedgerType.SIGNUP,
                amount=SIGNUP_BONUS,
                balance_after=user.balance,
            )
        )
        db.commit()
    except IntegrityError:  # 동시에 같은 이메일로 가입한 경우 DB UNIQUE가 막아줘요
        db.rollback()
        raise EmailAlreadyRegistered
    except Exception:
        db.rollback()
        raise
    return user
