"""회원가입 등 규칙이 있는 로직 (라우터가 아닌 서비스에 배치)"""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password, verify_password
from app.models import SIGNUP_BONUS, LedgerEntry, LedgerType, User
from app.schemas.auth import SignupForm


class EmailAlreadyRegistered(Exception):
    pass


# 없는 이메일에도 해시 검증을 한 번 수행하기 위한 더미 해시
# (응답 시간 차이로 가입 여부를 알아내는 것 방지)
_DUMMY_HASH = hash_password("dummy-password-for-timing")


def authenticate(db: Session, email: str, password: str) -> User | None:
    """이메일·비밀번호가 맞으면 User, 아니면 None (실패 이유는 구분하지 않음)"""
    user = db.scalar(select(User).where(User.school_email == email.strip().lower()))
    if user is None:
        verify_password(password, _DUMMY_HASH)
        return None
    return user if verify_password(password, user.password_hash) else None


def signup(db: Session, data: SignupForm) -> User:
    """가입 + 100,000P 지급 + 원장(SIGNUP) 기록을 한 트랜잭션으로 처리
    하나라도 실패하면 전부 롤백 (포인트만 생기고 기록이 없는 상태 방지)"""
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
        db.flush()  # user.id 확보 (커밋 전)
        db.add(
            LedgerEntry(
                user_id=user.id,
                type=LedgerType.SIGNUP,
                amount=SIGNUP_BONUS,
                balance_after=user.balance,
            )
        )
        db.commit()
    except IntegrityError:  # 동시 가입 시 DB UNIQUE 제약으로 차단
        db.rollback()
        raise EmailAlreadyRegistered
    except Exception:
        db.rollback()
        raise
    return user
