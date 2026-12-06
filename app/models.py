"""DB 테이블 정의: users, ledger, sessions, login_failures, pots, participations, order_items, comments, reports"""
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

    # 팟 상세 화면(detail.html) 상단에 '총대 정산 완료 N회' 신뢰도 지표를 표시하기 위한 계산 프로퍼티
    @property
    def settled_host_count(self) -> int:
        """총대로 정산 완료한 팟 횟수"""
        return sum(1 for p in self.hosted_pots if p.status == PotStatus.SETTLED.value)


class LedgerEntry(Base):
    """포인트 이동 기록(원장). 수정 없이 추가만 허용"""

    __tablename__ = "ledger"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    type: Mapped[LedgerType] = mapped_column(String(20))
    pot_id: Mapped[int | None] = mapped_column(ForeignKey("pots.id"), nullable=True, index=True)  # 관련 공동구매(없으면 NULL)
    amount: Mapped[int] = mapped_column(Integer)  # 늘면 +, 줄면 -
    balance_after: Mapped[int] = mapped_column(Integer)  # 변동 직후 잔액
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    user: Mapped[User] = relationship(back_populates="ledger_entries")
    # 원장 목록에 팟 제목을 보여주기 위한 연결 (읽기 전용)
    pot: Mapped["Pot | None"] = relationship(viewonly=True)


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
    # 목표 금액을 처음 채운 시각 (신청 수락 또는 총대 주문만으로 채웠을 때 기록, 그 전에는 NULL)
    recruited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ordered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    # 파이썬 코드에서 pot.host.nickname 형태로 총대 정보를 바로 꺼내기 위한 관계 설정 - User.hosted_pots와 양방향 연결
    host: Mapped[User] = relationship(back_populates="hosted_pots")

    # 템플릿 변수 약속(Pot 관계 및 계산 프로퍼티) ---
    participations: Mapped[list["Participation"]] = relationship(back_populates="pot")
    comments: Mapped[list["Comment"]] = relationship(
        back_populates="pot", order_by="Comment.created_at.asc()"
    )
    reports: Mapped[list["Report"]] = relationship(
        back_populates="pot", order_by="Report.created_at.asc()"
    )

    @property
    def open_reports(self) -> list["Report"]:
        """처리 중(OPEN)인 문제 신고 목록"""
        return [r for r in self.reports if r.status == ReportStatus.OPEN.value]

    @property
    def accepted(self) -> list["Participation"]:
        """확정된 신청 목록 (ACCEPTED · CONFIRMED · SETTLED, 총대 몫 포함)"""
        valid = {
            ParticipationStatus.ACCEPTED.value,
            ParticipationStatus.CONFIRMED.value,
            ParticipationStatus.SETTLED.value,
        }
        return [p for p in self.participations if p.status in valid]

    @property
    def pending(self) -> list["Participation"]:
        """수락 대기(PENDING) 신청 목록"""
        return [p for p in self.participations if p.status == ParticipationStatus.PENDING.value]

    @property
    def accepted_total(self) -> int:
        """확정 신청들의 주문 금액 합계"""
        return sum(p.item_total for p in self.accepted)

    @property
    def remaining_amount(self) -> int:
        """목표 금액까지 남은 금액 (0 미만이면 0)"""
        return max(0, self.goal_amount - self.accepted_total)

    @property
    def progress_percent(self) -> int:
        """목표 달성률 (0~100 정수)"""
        if self.goal_amount <= 0:
            return 100
        return min(100, int((self.accepted_total * 100) // self.goal_amount))

    @property
    def applicant_count(self) -> int:
        """PENDING + 확정 인원 수"""
        return len(self.pending) + len(self.accepted)

    @property
    def actual_delivery_fee(self) -> int:
        """실제 배송비 (무료배달 기준 충족 시 0)"""
        if self.free_delivery_min is not None and self.accepted_total >= self.free_delivery_min:
            return 0
        return self.delivery_fee

    @property
    def free_delivery_remaining(self) -> int | None:
        """무료배달까지 남은 금액 (기준 없으면 None, 넘었으면 0)"""
        if self.free_delivery_min is None:
            return None
        return max(0, self.free_delivery_min - self.accepted_total)

    @property
    def fee_per_person(self) -> int:
        """1인당 배송비 분담액 (확정 인원 기준 내림, 나누어떨어지지 않는 차액은 총대 부담, 0명이면 배송비 그대로)"""
        count = len(self.accepted)
        if count <= 0:
            return self.actual_delivery_fee
        return self.actual_delivery_fee // count

    @property
    def host_fee_share(self) -> int:
        """총대가 부담하는 배송비 (1인 분담액 + 나누어떨어지지 않는 차액)"""
        count = len(self.accepted)
        if count <= 0:
            return self.actual_delivery_fee
        return self.actual_delivery_fee - self.fee_per_person * (count - 1)
    # ---
    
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

    # 파이썬 코드에서 participation.pot 또는 participation.user로 바로 접근하기 위한 연결선 - Pot.participations와 양방향 연결
    pot: Mapped[Pot] = relationship(back_populates="participations")
    user: Mapped[User] = relationship()

    # 템플릿 변수 약속(Participation.items 및 is_host) ---
    items: Mapped[list["OrderItem"]] = relationship(
    back_populates="participation",
    cascade="all, delete-orphan",
    )
    
    @property
    def is_host(self) -> bool:
        """총대 본인 신청 여부"""
        return self.pot is not None and self.user_id == self.pot.host_id
    # ---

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

    # 파이썬 코드에서 order_item.participation 형태로 소속 신청 객체에 바로 접근하기 위한 연결선 - Participation.items와 양방향 연결
    participation: Mapped[Participation] = relationship(back_populates="items")

class Comment(Base):
    """팟 상세 페이지 댓글"""

    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(primary_key=True)  # 기본키(PK)
    pot_id: Mapped[int] = mapped_column(ForeignKey("pots.id"), index=True)  # 외래키(FK) (※ index=True는 조회 속도용 선택 옵션)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)  # 외래키(FK) (※ index=True는 선택)
    content: Mapped[str] = mapped_column(String(300))  # 댓글 내용 (1~300자 검증은 API 스키마/라우터에서 처리)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)  # 작성 시각

    # 파이썬 코드나 HTML 템플릿에서 comment.user.nickname 형태로 작성자 닉네임을 바로 꺼내기 위한 연결선 - ot.comments와 양방향 연결
    pot: Mapped[Pot] = relationship(back_populates="comments")
    user: Mapped[User] = relationship()


class PaymentStatus(str, enum.Enum):
    """충전 결제 주문 상태"""

    READY = "READY"  # 결제 대기 (결제창 호출 전후)
    PROCESSING = "PROCESSING"  # 승인 중 (토스 승인 API 응답 대기, 같은 주문의 두 번째 승인 차단)
    DONE = "DONE"  # 승인 완료 (포인트 충전됨)
    FAILED = "FAILED"  # 실패·취소


class PaymentOrder(Base):
    """토스페이먼츠 충전 결제 주문. 같은 order_id는 한 번만 충전"""

    __tablename__ = "payment_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)  # 충전하는 회원
    order_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # 토스 결제창에 넘기는 주문번호
    amount: Mapped[int] = mapped_column(Integer)  # 충전 금액 (원, 1원 = 1P)
    status: Mapped[str] = mapped_column(String(20), default=PaymentStatus.READY.value)  # 기본값 READY
    payment_key: Mapped[str | None] = mapped_column(String(200), nullable=True)  # 승인 후 토스 결제 키
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship()


class ReportStatus(str, enum.Enum):
    """문제 신고 처리 상태"""

    OPEN = "OPEN"  # 처리 중 (정산 보류)
    RESOLVED = "RESOLVED"  # 해결


class Report(Base):
    """문제 신고 (신고가 열려 있는 동안 팟 정산 보류)"""

    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(primary_key=True)  # 기본키(PK)
    pot_id: Mapped[int] = mapped_column(ForeignKey("pots.id"), index=True)  # 대상 팟
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)  # 신고자
    reason: Mapped[str] = mapped_column(String(300))  # 신고 사유 (미도착·수량 다름·상품 문제·기타)
    detail: Mapped[str | None] = mapped_column(String(300), nullable=True)  # 자세한 내용 (Figma 26, 선택)
    status: Mapped[str] = mapped_column(String(20), default=ReportStatus.OPEN.value, index=True)  # 기본값 OPEN
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)  # 신고 시각

    pot: Mapped[Pot] = relationship(back_populates="reports")
    user: Mapped[User] = relationship()