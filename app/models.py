"""DB 테이블 정의: users, ledger, sessions, login_failures"""
import enum
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, event, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

SIGNUP_BONUS = 100_000  # 가입 지급 포인트


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Dorm(str, enum.Enum):
    """가입 시 선택하는 사는 곳"""

    GAON_1 = "가온Ⅰ관"
    GAON_2 = "가온Ⅱ관"
    INTERNATIONAL = "국제기숙사"


class LedgerType(str, enum.Enum):
    """원장에 기록하는 포인트 변동 종류"""

    SIGNUP = "SIGNUP"  # 가입 지급
    CHARGE = "CHARGE"  # 충전
    HOLD = "HOLD"  # 공동구매 대금 에스크로 보관
    REFUND = "REFUND"  # 환불
    SETTLE = "SETTLE"  # 정산


class User(Base):
    __tablename__ = "users"
    # 잔액 음수 방지 (DB 차원의 추가 방어)
    __table_args__ = (CheckConstraint("balance >= 0", name="ck_users_balance_nonnegative"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # 학교 이메일 = 로그인 아이디 (소문자로 저장, 중복 가입 불가)
    school_email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))  # 비밀번호 원문 저장 금지
    nickname: Mapped[str] = mapped_column(String(30))
    dorm: Mapped[str] = mapped_column(String(20))  # Dorm 값 중 하나
    balance: Mapped[int] = mapped_column(Integer, default=SIGNUP_BONUS)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    ledger_entries: Mapped[list["LedgerEntry"]] = relationship(back_populates="user")

    # 김지원 추가 - 파이썬에서 user.hosted_pots로 내가 만든 팟 목록을 바로 꺼내기 위한 편의 연결선
    hosted_pots: Mapped[list["Pot"]] = relationship(back_populates="host")



class LedgerEntry(Base):
    """포인트 이동 기록(원장). 수정 없이 추가만 허용"""

    __tablename__ = "ledger"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    type: Mapped[LedgerType] = mapped_column(String(20))
    pot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 관련 공동구매(없으면 NULL)
    amount: Mapped[int] = mapped_column(Integer)  # 늘면 +, 줄면 -
    balance_after: Mapped[int] = mapped_column(Integer)  # 변동 직후 잔액
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    user: Mapped[User] = relationship(back_populates="ledger_entries")


@event.listens_for(LedgerEntry, "before_update")
@event.listens_for(LedgerEntry, "before_delete")
def _ledger_is_append_only(mapper, connection, target):
    """원장 수정·삭제 금지 (정정은 반대 방향 기록 추가)"""
    raise RuntimeError("원장은 수정하거나 삭제할 수 없어요.")


class UserSession(Base):
    """로그인 세션. 쿠키에는 무작위 토큰, DB에는 토큰 해시만 저장
    (DB 유출 시에도 토큰 보호, 로그아웃 시 행 삭제로 즉시 무효)"""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LoginFailure(Base):
    """로그인 실패 기록 (단시간 반복 실패 시 로그인 제한에 사용)"""

    __tablename__ = "login_failures"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    ip: Mapped[str] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)

class PotCategory(str, enum.Enum):
    """공동구매 팟 분류 태그"""

    DELIVERY = "배달"
    GROCERY = "식료품"
    DAILY = "생필품"
    ETC = "기타"

class PotStatus(str, enum.Enum):
    """공동구매 팟 진행 상태"""

    RECRUITING = "RECRUITING"  # 모집 중
    ORDERED = "ORDERED"  # 주문 완료
    ARRIVED = "ARRIVED"  # 도착(수령 확인 대기)
    ON_HOLD = "ON_HOLD"  # 정산 보류
    SETTLED = "SETTLED"  # 정산 완료
    CANCELED = "CANCELED"  # 취소

class Pot(Base):
    """공동구매 팟"""

    __tablename__ = "pots"

    id: Mapped[int] = mapped_column(primary_key=True)  # 기본키(PK)
    host_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)  # 외래키(FK) (※ index=True는 조회 속도용 선택 옵션)
    title: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(20), index=True)  # (※ index=True는 선택)
    site_name: Mapped[str] = mapped_column(String(50))
    goal_amount: Mapped[int] = mapped_column(Integer)
    delivery_fee: Mapped[int] = mapped_column(Integer)
    free_delivery_min: Mapped[int | None] = mapped_column(Integer, nullable=True)  # ERD에 정의된 선택 입력 컬럼(NULL 허용)
    pickup_place: Mapped[str] = mapped_column(String(100))
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)  # (※ index=True는 선택)
    status: Mapped[str] = mapped_column(String(20), default=PotStatus.RECRUITING.value, index=True)  # 기본값 RECRUITING
    recruited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    ordered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    # 파이썬 코드에서 pot.host.nickname 형태로 총대 정보를 바로 꺼내기 위한 관계 설정 (지워도 DB 테이블은 정상 생성됨)
    host: Mapped[User] = relationship()
    
class ParticipationStatus(str, enum.Enum):
    """팟 참여 신청 상태"""

    PENDING = "PENDING"  # 수락 대기
    ACCEPTED = "ACCEPTED"  # 확정
    REJECTED = "REJECTED"  # 거절
    CANCELED = "CANCELED"  # 신청 취소
    CONFIRMED = "CONFIRMED"  # 수령 확인
    SETTLED = "SETTLED"  # 정산됨
    REFUNDED = "REFUNDED"  # 환불


class Participation(Base):
    """공동구매 팟 참여 신청 내역"""

    __tablename__ = "participations"

    __table_args__ = (
        UniqueConstraint("pot_id", "user_id", name="uq_participations_pot_user"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    pot_id: Mapped[int] = mapped_column(ForeignKey("pots.id"), index=True)  # 외래키(FK) (※ index=True는 조회 속도용 선택 옵션)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)  # 외래키(FK) (※ index=True는 선택)
    item_total: Mapped[int] = mapped_column(Integer)  # 내 주문 합계
    fee_share: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 정산 때 확정되는 배송비 분담액(NULL 허용)
    held_amount: Mapped[int] = mapped_column(Integer)  # 보류된 포인트 (총대 본인 신청은 0)
    status: Mapped[str] = mapped_column(String(20), default=ParticipationStatus.PENDING.value, index=True)  # 기본값 PENDING
    reject_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)  # 거절 사유(NULL 허용)
    request_note: Mapped[str | None] = mapped_column(String(100), nullable=True)  # 요청사항(NULL 허용)
    link: Mapped[str | None] = mapped_column(String(300), nullable=True)  # 상품 링크(NULL 허용)
    image_path: Mapped[str | None] = mapped_column(String(200), nullable=True)  # 상품 사진 경로(NULL 허용)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)  # 참여 시각
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # 수령 확인 시각(NULL 허용)

    # 파이썬 코드에서 participation.pot 또는 participation.user로 바로 접근하기 위한 연결선
    pot: Mapped[Pot] = relationship()
    user: Mapped[User] = relationship()

class OrderItem(Base):
    """참여 신청별 주문 메뉴/상품 항목"""

    __tablename__ = "order_items"

    # ERD 제약조건("qty 1 이상", "price 0 이상")을 DB 차원에서 보장
    __table_args__ = (
        CheckConstraint("qty >= 1", name="ck_order_items_qty_positive"),
        CheckConstraint("price >= 0", name="ck_order_items_price_nonnegative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)  # 기본키(PK)
    participation_id: Mapped[int] = mapped_column(ForeignKey("participations.id"), index=True)  # 외래키(FK) (※ index=True는 조회 속도용 선택 옵션)
    name: Mapped[str] = mapped_column(String(100))  # 메뉴·상품명
    qty: Mapped[int] = mapped_column(Integer)  # 수량 (1 이상)
    price: Mapped[int] = mapped_column(Integer)  # 금액 (0 이상)

    # 파이썬 코드에서 order_item.participation 형태로 소속 신청 객체에 바로 접근하기 위한 연결선
    participation: Mapped[Participation] = relationship()

class Comment(Base):
    """팟 상세 페이지 댓글"""

    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(primary_key=True)  # 기본키(PK)
    pot_id: Mapped[int] = mapped_column(ForeignKey("pots.id"), index=True)  # 외래키(FK) (※ index=True는 조회 속도용 선택 옵션)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)  # 외래키(FK) (※ index=True는 선택)
    content: Mapped[str] = mapped_column(String(300))  # 댓글 내용 (1~300자 검증은 API 스키마/라우터에서 처리)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)  # 작성 시각

    # 파이썬 코드나 HTML 템플릿에서 comment.user.nickname 형태로 작성자 닉네임을 바로 꺼내기 위한 연결선
    pot: Mapped[Pot] = relationship()
    user: Mapped[User] = relationship()