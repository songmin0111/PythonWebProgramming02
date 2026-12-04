"""지갑·거래 원장 조회와 토스페이먼츠 포인트 충전 처리"""
import base64
import secrets
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.models import (
    LedgerEntry,
    LedgerType,
    Participation,
    ParticipationStatus,
    PaymentOrder,
    PaymentStatus,
    Pot,
    User,
)

CHARGE_AMOUNTS = [10000, 30000, 50000, 100000]  # 허용 충전 금액 (원 = P)
DAILY_CHARGE_LIMIT = 5  # 하루 충전 요청 횟수 제한
LEDGER_FILTERS = ["HOLD", "SETTLE", "REFUND"]  # 지갑 화면 필터 (빈 값은 전체)
TOSS_CONFIRM_URL = "https://api.tosspayments.com/v1/payments/confirm"
KST = timezone(timedelta(hours=9))

# 아직 정산·환불되지 않아 보관 중인 신청 상태
HELD_STATUSES = {
    ParticipationStatus.PENDING.value,
    ParticipationStatus.ACCEPTED.value,
    ParticipationStatus.CONFIRMED.value,
}


class InvalidChargeAmount(Exception):
    """허용하지 않는 충전 금액"""


class ChargeLimitExceeded(Exception):
    """하루 충전 요청 횟수 초과"""


class PaymentOrderNotFound(Exception):
    """내 충전 주문이 없음"""


class PaymentNotConfirmed(Exception):
    """승인 실패 (금액 불일치, 이미 처리된 주문, 토스 승인 거절 등)"""


class TossConfirmError(Exception):
    """토스 승인 API 오류"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


# ---------- 지갑 · 거래 원장 ----------
def list_entries(db: Session, user: User, type_: str = "") -> list[LedgerEntry]:
    """내 원장 최신순. type_이 HOLD·SETTLE·REFUND면 그 종류만"""
    stmt = (
        select(LedgerEntry)
        .options(joinedload(LedgerEntry.pot))
        .where(LedgerEntry.user_id == user.id)
        .order_by(LedgerEntry.created_at.desc(), LedgerEntry.id.desc())
    )
    if type_ in LEDGER_FILTERS:
        stmt = stmt.where(LedgerEntry.type == type_)
    return list(db.scalars(stmt).unique())


def held_total(db: Session, user: User) -> int:
    """보관 중 포인트: 아직 정산·환불되지 않은 내 신청의 held_amount 합 (총대 몫은 0)"""
    stmt = (
        select(func.coalesce(func.sum(Participation.held_amount), 0))
        .join(Pot, Pot.id == Participation.pot_id)
        .where(
            Participation.user_id == user.id,
            Participation.status.in_(HELD_STATUSES),
            Pot.host_id != user.id,
        )
    )
    return int(db.scalar(stmt) or 0)


# ---------- 충전 주문 ----------
def _today_start_utc() -> datetime:
    now_kst = datetime.now(KST)
    return now_kst.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def create_order(db: Session, user: User, amount: int) -> PaymentOrder:
    """충전 주문(READY) 저장. 허용 금액과 하루 횟수 제한을 확인"""
    if amount not in CHARGE_AMOUNTS:
        raise InvalidChargeAmount
    today_count = db.scalar(
        select(func.count(PaymentOrder.id)).where(
            PaymentOrder.user_id == user.id,
            PaymentOrder.created_at >= _today_start_utc(),
        )
    )
    if today_count >= DAILY_CHARGE_LIMIT:
        raise ChargeLimitExceeded

    # 토스 orderId 규칙: 6~64자, 영문·숫자·-·_·=
    order = PaymentOrder(user_id=user.id, order_id=f"dukpot-{secrets.token_urlsafe(18)}", amount=amount)
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


def get_my_order(db: Session, user: User, order_id: str) -> PaymentOrder:
    order = db.scalar(
        select(PaymentOrder).where(PaymentOrder.order_id == order_id, PaymentOrder.user_id == user.id)
    )
    if order is None:
        raise PaymentOrderNotFound
    return order


def toss_confirm(payment_key: str, order_id: str, amount: int) -> dict:
    """토스 결제 승인 API 호출. 시크릿 키 + ':'를 base64로 Basic 인증"""
    secret = get_settings().toss_secret_key
    auth = base64.b64encode(f"{secret}:".encode()).decode()
    try:
        res = httpx.post(
            TOSS_CONFIRM_URL,
            headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"},
            json={"paymentKey": payment_key, "orderId": order_id, "amount": amount},
            timeout=10,
        )
    except httpx.HTTPError:
        raise TossConfirmError("NETWORK_ERROR", "결제 서버에 연결하지 못했어요")
    data = res.json() if res.content else {}
    if res.status_code != 200:
        raise TossConfirmError(data.get("code", "UNKNOWN"), data.get("message", "결제 승인에 실패했어요"))
    return data


def confirm_charge(
    db: Session, user: User, payment_key: str, order_id: str, amount: int, confirm=None,
) -> PaymentOrder:
    """successUrl 처리: 금액 검증 → 토스 승인 → 잔액 증가 + 원장 CHARGE(+) + 주문 DONE.
    READY 조건으로 상태를 바꿔 같은 주문을 두 번 충전하지 않음"""
    confirm = confirm or toss_confirm  # 테스트에서 toss_confirm을 바꿔 끼울 수 있게 호출 시점에 찾음
    order = get_my_order(db, user, order_id)
    if order.status == PaymentStatus.DONE.value:
        return order  # 새로고침 등으로 다시 들어온 경우: 이미 충전됨
    if order.status != PaymentStatus.READY.value:
        raise PaymentNotConfirmed("이미 실패 처리된 주문이에요")
    if amount != order.amount:
        _mark_failed(db, order)
        raise PaymentNotConfirmed("결제 금액이 주문 금액과 달라요")

    # 승인 API 호출 전에 READY → DONE으로 선점 (동시 요청 중 하나만 통과)
    now = datetime.now(timezone.utc)
    claimed = db.execute(
        update(PaymentOrder)
        .where(PaymentOrder.id == order.id, PaymentOrder.status == PaymentStatus.READY.value)
        .values(status=PaymentStatus.DONE.value, payment_key=payment_key, approved_at=now)
    ).rowcount
    if claimed != 1:
        db.rollback()
        raise PaymentNotConfirmed("이미 처리 중인 주문이에요")

    try:
        result = confirm(payment_key, order_id, amount)
        if result.get("status") != "DONE":
            raise TossConfirmError(result.get("status", "UNKNOWN"), "결제가 승인되지 않았어요")
        user.balance += amount
        db.add(
            LedgerEntry(
                user_id=user.id,
                type=LedgerType.CHARGE.value,
                amount=amount,  # 충전은 +
                balance_after=user.balance,
                created_at=now,
            )
        )
        db.commit()
    except TossConfirmError as e:
        db.rollback()
        _mark_failed(db, order)
        raise PaymentNotConfirmed(e.message)
    except Exception:
        db.rollback()
        raise
    db.refresh(order)
    return order


def _mark_failed(db: Session, order: PaymentOrder) -> None:
    db.execute(
        update(PaymentOrder)
        .where(PaymentOrder.id == order.id, PaymentOrder.status == PaymentStatus.READY.value)
        .values(status=PaymentStatus.FAILED.value)
    )
    db.commit()
    db.refresh(order)


def fail_order(db: Session, user: User, order_id: str) -> PaymentOrder | None:
    """failUrl 처리: 결제 대기 주문을 FAILED로 (잔액 변동 없음). 주문이 없으면 None"""
    try:
        order = get_my_order(db, user, order_id)
    except PaymentOrderNotFound:
        return None
    _mark_failed(db, order)
    return order


def charge_entry(db: Session, user: User, order: PaymentOrder) -> LedgerEntry | None:
    """충전 주문으로 생긴 CHARGE 원장 (승인 시각과 같은 시각에 기록). 충전 완료 화면의 충전 전 잔액용"""
    return db.scalar(
        select(LedgerEntry).where(
            LedgerEntry.user_id == user.id,
            LedgerEntry.type == LedgerType.CHARGE.value,
            LedgerEntry.amount == order.amount,
            LedgerEntry.created_at == order.approved_at,
        )
    )
