"""지갑·거래 원장 조회와 토스페이먼츠 포인트 충전 처리"""
import base64
import secrets
from datetime import datetime, timedelta, timezone

import httpx
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.util import identity_key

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


class InsufficientPointsError(Exception):
    """보유 포인트 부족 (shortage 포함)"""

    def __init__(self, shortage: int):
        self.shortage = shortage
        super().__init__(f"보유 포인트가 {shortage}P 부족해요")


# ---------- 잔액 변경 (모든 포인트 이동은 여기로) ----------
def sync_loaded(db: Session, model, pk: int, **values) -> None:
    """조건부 UPDATE로 DB 값을 바꾼 뒤, 세션에 이미 읽어 둔 객체가 있으면 같은 값으로 맞춰 둠"""
    obj = db.identity_map.get(identity_key(model, pk))
    if obj is not None:
        for key, value in values.items():
            set_committed_value(obj, key, value)


def change_balance(
    db: Session,
    user_id: int,
    amount: int,
    ledger_type: str,
    pot_id: int | None = None,
    created_at: datetime | None = None,
) -> int:
    """잔액을 DB에서 바로 계산해 바꾸고(balance = balance ± amount) 원장에 기록. 커밋은 호출한 쪽에서.
    파이썬에서 읽어 둔 잔액으로 덮어쓰지 않으므로 동시 요청이 와도 차감이 사라지지 않음.
    차감(amount < 0)은 잔액이 충분할 때만 바뀌고, 모자라면 아무것도 바꾸지 않고 InsufficientPointsError.
    원장의 balance_after는 UPDATE 직후 DB가 돌려준 실제 잔액. 바뀐 잔액을 반환"""
    stmt = update(User).where(User.id == user_id)
    if amount < 0:
        stmt = stmt.where(User.balance >= -amount)
    new_balance = db.execute(
        stmt.values(balance=User.balance + amount)
        .returning(User.balance)
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    if new_balance is None:
        current = db.scalar(select(User.balance).where(User.id == user_id)) or 0
        raise InsufficientPointsError(shortage=max(1, -amount - current))

    sync_loaded(db, User, user_id, balance=new_balance)
    entry = LedgerEntry(
        user_id=user_id, type=ledger_type, pot_id=pot_id, amount=amount, balance_after=new_balance
    )
    if created_at is not None:
        entry.created_at = created_at
    db.add(entry)
    return new_balance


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


async def toss_confirm(payment_key: str, order_id: str, amount: int) -> dict:
    """토스 결제 승인 API 호출. 시크릿 키 + ':'를 base64로 Basic 인증.
    외부 서버 응답을 기다리는 동안 다른 요청을 처리할 수 있게 비동기로 호출"""
    secret = get_settings().toss_secret_key
    auth = base64.b64encode(f"{secret}:".encode()).decode()
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            res = await client.post(
                TOSS_CONFIRM_URL,
                headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"},
                json={"paymentKey": payment_key, "orderId": order_id, "amount": amount},
            )
    except httpx.HTTPError:
        raise TossConfirmError("NETWORK_ERROR", "결제 서버에 연결하지 못했어요")
    data = res.json() if res.content else {}
    if res.status_code != 200:
        raise TossConfirmError(data.get("code", "UNKNOWN"), data.get("message", "결제 승인에 실패했어요"))
    return data


async def confirm_charge(
    db: Session, user: User, payment_key: str, order_id: str, amount: int, confirm=None,
) -> PaymentOrder:
    """successUrl 처리: 금액 검증 → 토스 승인 → 잔액 증가 + 원장 CHARGE(+) + 주문 DONE.
    READY → PROCESSING 선점을 먼저 커밋해 같은 주문을 두 번 승인하지 않고,
    토스 API(최대 10초)는 DB 쓰기 잠금 없이 기다림. 그동안 다른 사람의 쓰기 요청도 바로 처리됨.
    DB 작업은 동기 SQLAlchemy라서 이벤트 루프를 막지 않게 스레드풀에서 실행"""
    confirm = confirm or toss_confirm  # 테스트에서 toss_confirm을 바꿔 끼울 수 있게 호출 시점에 찾음
    order, user_id, already_done = await run_in_threadpool(
        _claim_order, db, user, payment_key, order_id, amount
    )
    if already_done:
        return order

    try:
        result = await confirm(payment_key, order_id, amount)  # DB 트랜잭션 밖에서 대기
        if result.get("status") != "DONE":
            raise TossConfirmError(result.get("status", "UNKNOWN"), "결제가 승인되지 않았어요")
    except TossConfirmError as e:
        await run_in_threadpool(_mark_failed, db, order, PaymentStatus.PROCESSING.value)
        raise PaymentNotConfirmed(e.message)
    except BaseException:
        # 예상 못 한 오류나 요청 취소: 결제 대기(READY)로 되돌려 다시 시도할 수 있게 함
        # (취소된 상태에서는 await를 할 수 없어 바로 실행)
        _set_status(db, order, PaymentStatus.PROCESSING.value, PaymentStatus.READY.value)
        raise

    return await run_in_threadpool(_complete_charge, db, order, user_id, amount)


def _claim_order(
    db: Session, user: User, payment_key: str, order_id: str, amount: int,
) -> tuple[PaymentOrder, int, bool]:
    """주문·금액 확인 후 READY → PROCESSING 선점. (주문, 회원 번호, 이미 충전됐는지)를 돌려줌"""
    user_id = user.id  # 커밋 뒤에 다시 읽지 않도록 미리 꺼내 둠
    order = get_my_order(db, user, order_id)
    if order.status == PaymentStatus.DONE.value:
        return order, user_id, True  # 새로고침 등으로 다시 들어온 경우: 이미 충전됨
    if order.status == PaymentStatus.PROCESSING.value:
        raise PaymentNotConfirmed("이미 처리 중인 주문이에요")
    if order.status != PaymentStatus.READY.value:
        raise PaymentNotConfirmed("이미 실패 처리된 주문이에요")
    if amount != order.amount:
        _mark_failed(db, order)
        raise PaymentNotConfirmed("결제 금액이 주문 금액과 달라요")

    # 승인 API 호출 전에 READY → PROCESSING으로 선점하고 바로 커밋 (동시 요청 중 하나만 통과, 잠금 해제)
    claimed = db.execute(
        update(PaymentOrder)
        .where(PaymentOrder.id == order.id, PaymentOrder.status == PaymentStatus.READY.value)
        .values(status=PaymentStatus.PROCESSING.value, payment_key=payment_key)
    ).rowcount
    if claimed != 1:
        db.rollback()
        raise PaymentNotConfirmed("이미 처리 중인 주문이에요")
    db.commit()
    return order, user_id, False


def _complete_charge(db: Session, order: PaymentOrder, user_id: int, amount: int) -> PaymentOrder:
    # 승인 성공: 새 트랜잭션에서 PROCESSING → DONE + 잔액 증가 + 원장 CHARGE(+)
    now = datetime.now(timezone.utc)
    try:
        done = db.execute(
            update(PaymentOrder)
            .where(PaymentOrder.id == order.id, PaymentOrder.status == PaymentStatus.PROCESSING.value)
            .values(status=PaymentStatus.DONE.value, approved_at=now)
        ).rowcount
        if done != 1:
            raise PaymentNotConfirmed("이미 처리 중인 주문이에요")
        change_balance(db, user_id, amount, LedgerType.CHARGE.value, created_at=now)  # 충전은 +
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(order)
    return order


def _set_status(db: Session, order: PaymentOrder, from_status: str, to_status: str) -> None:
    db.rollback()
    db.execute(
        update(PaymentOrder)
        .where(PaymentOrder.id == order.id, PaymentOrder.status == from_status)
        .values(status=to_status)
    )
    db.commit()
    db.refresh(order)


def _mark_failed(db: Session, order: PaymentOrder, from_status: str = PaymentStatus.READY.value) -> None:
    _set_status(db, order, from_status, PaymentStatus.FAILED.value)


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
