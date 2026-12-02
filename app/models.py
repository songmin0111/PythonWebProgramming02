"""DB 표(테이블) 정의. 지금은 users와 ledger 두 개만 있어요."""
import enum
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

SIGNUP_BONUS = 100_000  # 가입 시 지급하는 포인트


def _now() -> datetime:
    return datetime.now(timezone.utc)


class LedgerType(str, enum.Enum):
    """원장에 기록되는 포인트 변동 종류."""

    SIGNUP = "SIGNUP"  # 가입 지급
    CHARGE = "CHARGE"  # 충전
    PAY = "PAY"  # 공동구매 결제(에스크로 보관)
    REFUND = "REFUND"  # 환불
    SETTLE = "SETTLE"  # 정산


class User(Base):
    __tablename__ = "users"
    # DB 차원에서도 잔액이 음수가 되지 못하게 막아요 (코드 버그가 있어도 한 번 더 방어).
    __table_args__ = (CheckConstraint("balance >= 0", name="ck_users_balance_nonnegative"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    nickname: Mapped[str] = mapped_column(String(30))
    password_hash: Mapped[str] = mapped_column(String(255))  # 비밀번호 원문은 저장하지 않아요
    balance: Mapped[int] = mapped_column(Integer, default=SIGNUP_BONUS)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    ledger_entries: Mapped[list["LedgerEntry"]] = relationship(back_populates="user")


class LedgerEntry(Base):
    """포인트가 오간 기록(원장). 한 번 쓴 기록은 고치지 않고 쌓기만 해요."""

    __tablename__ = "ledger"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    type: Mapped[LedgerType] = mapped_column(String(20))
    amount: Mapped[int] = mapped_column(Integer)  # 늘면 +, 줄면 -
    balance_after: Mapped[int] = mapped_column(Integer)  # 변동 직후 잔액
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    user: Mapped[User] = relationship(back_populates="ledger_entries")
