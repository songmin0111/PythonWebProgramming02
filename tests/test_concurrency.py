"""동시 요청 테스트 (#66)

두 요청이 거의 동시에 들어온 상황을 세션 두 개로 흉내 낸다.
(세션은 읽어 둔 객체를 참조가 남아 있는 동안만 기억하므로, 읽어 둔 값은 변수에 잡아 둔다)
세션 B가 먼저 데이터를 읽어 두고(요청 B가 읽은 시점), 세션 A가 처리·커밋한 뒤(요청 A 완료),
세션 B가 처음 읽어 둔 옛 값을 가진 채로 처리한다.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import joinedload

from app.database import SessionLocal
from app.models import (
    LedgerEntry, LedgerType, OrderItem, Participation, ParticipationStatus, PaymentOrder, PaymentStatus, Pot,
    PotStatus, User,
)
from app.schemas.pots import OrderItemInput, ParticipationCreateForm
from app.services import pots as pot_service
from app.services import wallet as wallet_service


def _user(db, email, balance=100_000) -> User:
    user = User(school_email=email, password_hash="x", nickname=email[:6], dorm="가온Ⅰ관", balance=balance)
    db.add(user)
    db.commit()
    return user


def _pot(db, host, status=PotStatus.RECRUITING.value, delivery_fee=3000, free_delivery_min=None) -> Pot:
    pot = Pot(
        host_id=host.id, title="동시 요청 팟", description="설명", category="배달", site_name="배민",
        goal_amount=10000, delivery_fee=delivery_fee, free_delivery_min=free_delivery_min,
        pickup_place="가온1관", deadline=datetime.now(timezone.utc) + timedelta(days=1), status=status,
    )
    db.add(pot)
    db.flush()
    db.add(Participation(pot_id=pot.id, user_id=host.id, item_total=10000, held_amount=0,
                         status=ParticipationStatus.ACCEPTED.value))
    db.commit()
    return pot


def _member(db, pot, user, status, item_total=10000, held=13000) -> Participation:
    user.balance -= held
    part = Participation(pot_id=pot.id, user_id=user.id, item_total=item_total, held_amount=held, status=status)
    db.add(part)
    db.flush()
    db.add(OrderItem(participation_id=part.id, name="마라탕", qty=1, price=item_total))
    db.commit()
    return part


def _form(price: int) -> ParticipationCreateForm:
    return ParticipationCreateForm(items=[OrderItemInput(name="마라탕", qty=1, price=price)], request_note="", link="")


def _load_pot(session, pot_id):
    """요청이 팟·참여자·회원을 읽어 둔 상태를 흉내 냄"""
    return session.scalars(
        select(Pot).options(
            joinedload(Pot.host),
            joinedload(Pot.participations).joinedload(Participation.user),
            joinedload(Pot.reports),
        ).where(Pot.id == pot_id)
    ).unique().first()


def _ledger_sum(db, user_id) -> int:
    return db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(LedgerEntry.user_id == user_id))


def test_join_two_pots_at_once_rejects_second_when_points_short(db):
    # 잔액 20,000P인 회원이 두 팟에 15,000P(주문 12,000 + 배송비 3,000)씩 동시에 신청
    host = _user(db, "host1234@duksung.ac.kr")
    member = _user(db, "member01@duksung.ac.kr", balance=20000)
    pot_a, pot_b = _pot(db, host), _pot(db, host)

    sess_a, sess_b = SessionLocal(), SessionLocal()
    try:
        stale_b = sess_b.get(User, member.id)  # 요청 B가 잔액 20,000을 읽어 둠
        assert stale_b.balance == 20000

        pot_service.join_pot(sess_a, pot_a.id, sess_a.get(User, member.id), _form(12000))
        with pytest.raises(pot_service.InsufficientPointsError):
            pot_service.join_pot(sess_b, pot_b.id, stale_b, _form(12000))
    finally:
        sess_a.close()
        sess_b.close()

    db.expire_all()
    member = db.get(User, member.id)
    held = db.scalar(
        select(func.coalesce(func.sum(Participation.held_amount), 0)).where(Participation.user_id == member.id)
    )
    assert held == 15000  # 두 번째 신청은 저장되지 않음
    assert member.balance == 5000
    assert member.balance + held == 20000  # 포인트가 생기거나 사라지지 않음
    assert _ledger_sum(db, member.id) == -15000


def test_last_two_confirm_at_once_still_settles(db):
    host = _user(db, "host1234@duksung.ac.kr")
    m1 = _user(db, "member01@duksung.ac.kr")
    m2 = _user(db, "member02@duksung.ac.kr")
    pot = _pot(db, host, status=PotStatus.ARRIVED.value)
    _member(db, pot, m1, ParticipationStatus.ACCEPTED.value)
    _member(db, pot, m2, ParticipationStatus.ACCEPTED.value)

    sess_a, sess_b = SessionLocal(), SessionLocal()
    try:
        stale = _load_pot(sess_b, pot.id)  # noqa: F841 (참조를 잡아 둬야 세션이 옛 값을 유지)  # 요청 B가 "둘 다 미확인" 상태를 읽어 둠
        pot_service.confirm_receipt(sess_a, pot.id, sess_a.get(User, m1.id))
        pot_service.confirm_receipt(sess_b, pot.id, sess_b.get(User, m2.id))
    finally:
        sess_a.close()
        sess_b.close()

    db.expire_all()
    pot = db.get(Pot, pot.id)
    assert pot.status == PotStatus.SETTLED.value
    # 배송비 3,000 ÷ 3명 = 1,000P씩, 참여자 환불 13,000 - 10,000 - 1,000 = 2,000P
    assert db.get(User, m1.id).balance == 100_000 - 13000 + 2000
    assert db.get(User, m2.id).balance == 100_000 - 13000 + 2000
    assert db.get(User, host.id).balance == 100_000 + 22000
    settles = db.scalars(select(LedgerEntry).where(LedgerEntry.type == LedgerType.SETTLE.value)).all()
    assert len(settles) == 1


def test_settle_runs_only_once(db):
    # 두 요청이 모두 "전원 확인"으로 보고 정산을 시도해도 한 번만 정산
    host = _user(db, "host1234@duksung.ac.kr")
    m1 = _user(db, "member01@duksung.ac.kr")
    pot = _pot(db, host, status=PotStatus.ARRIVED.value)
    _member(db, pot, m1, ParticipationStatus.CONFIRMED.value)

    sess_a, sess_b = SessionLocal(), SessionLocal()
    try:
        pot_a, pot_b = _load_pot(sess_a, pot.id), _load_pot(sess_b, pot.id)
        for sess, p in ((sess_a, pot_a), (sess_b, pot_b)):
            pot_service._settle_if_all_confirmed(sess, p)
            sess.commit()
    finally:
        sess_a.close()
        sess_b.close()

    db.expire_all()
    assert db.scalar(select(func.count()).where(LedgerEntry.type == LedgerType.SETTLE.value)) == 1
    assert db.scalar(select(func.count()).where(LedgerEntry.type == LedgerType.REFUND.value)) == 1
    assert db.get(User, host.id).balance == 100_000 + 10000 + 1500


def test_leave_double_click_refunds_once(db):
    host = _user(db, "host1234@duksung.ac.kr")
    m1 = _user(db, "member01@duksung.ac.kr")
    pot = _pot(db, host)
    part = _member(db, pot, m1, ParticipationStatus.PENDING.value)

    sess_a, sess_b = SessionLocal(), SessionLocal()
    try:
        stale = _load_pot(sess_b, pot.id)  # noqa: F841 (참조를 잡아 둬야 세션이 옛 값을 유지)
        pot_service.cancel_participation(sess_a, pot.id, part.id, sess_a.get(User, m1.id))
        with pytest.raises(pot_service.InvalidParticipationState):
            pot_service.cancel_participation(sess_b, pot.id, part.id, sess_b.get(User, m1.id))
    finally:
        sess_a.close()
        sess_b.close()

    db.expire_all()
    assert db.get(User, m1.id).balance == 100_000  # 13,000P 한 번만 환불


def test_cancel_pot_double_click_refunds_once(db):
    host = _user(db, "host1234@duksung.ac.kr")
    m1 = _user(db, "member01@duksung.ac.kr")
    pot = _pot(db, host)
    _member(db, pot, m1, ParticipationStatus.ACCEPTED.value)

    sess_a, sess_b = SessionLocal(), SessionLocal()
    try:
        stale = _load_pot(sess_b, pot.id)  # noqa: F841 (참조를 잡아 둬야 세션이 옛 값을 유지)
        pot_service.cancel_pot(sess_a, pot.id, sess_a.get(User, host.id))
        with pytest.raises(pot_service.InvalidPotState):
            pot_service.cancel_pot(sess_b, pot.id, sess_b.get(User, host.id))
    finally:
        sess_a.close()
        sess_b.close()

    db.expire_all()
    assert db.get(User, m1.id).balance == 100_000


def test_leave_while_host_cancels_refunds_once(db):
    # 참여자가 신청 취소하는 동안 총대가 팟을 취소해도 환불은 한 번
    host = _user(db, "host1234@duksung.ac.kr")
    m1 = _user(db, "member01@duksung.ac.kr")
    pot = _pot(db, host)
    part = _member(db, pot, m1, ParticipationStatus.PENDING.value)

    sess_a, sess_b = SessionLocal(), SessionLocal()
    try:
        stale = _load_pot(sess_b, pot.id)  # noqa: F841 (참조를 잡아 둬야 세션이 옛 값을 유지)  # 총대 요청이 "대기 중" 상태를 읽어 둠
        pot_service.cancel_participation(sess_a, pot.id, part.id, sess_a.get(User, m1.id))
        pot_service.cancel_pot(sess_b, pot.id, sess_b.get(User, host.id))
    finally:
        sess_a.close()
        sess_b.close()

    db.expire_all()
    assert db.get(User, m1.id).balance == 100_000
    assert db.get(Participation, part.id).status == ParticipationStatus.CANCELED.value


def test_ledger_balance_after_matches_real_balance(db):
    # 원장 balance_after는 DB에서 계산된 실제 잔액
    host = _user(db, "host1234@duksung.ac.kr")
    m1 = _user(db, "member01@duksung.ac.kr", balance=20000)
    pot_a, pot_b = _pot(db, host), _pot(db, host)
    pot_service.join_pot(db, pot_a.id, m1, _form(5000))
    pot_service.join_pot(db, pot_b.id, m1, _form(4000))

    db.expire_all()
    entries = db.scalars(
        select(LedgerEntry).where(LedgerEntry.user_id == m1.id).order_by(LedgerEntry.id)
    ).all()
    assert [(e.amount, e.balance_after) for e in entries] == [(-8000, 12000), (-7000, 5000)]
    assert db.get(User, m1.id).balance == 5000


# ---------- #69 충전 승인 중 DB 잠금 · 동시 신청 ----------
def _order(db, user, amount=30000) -> PaymentOrder:
    order = PaymentOrder(user_id=user.id, order_id=f"dukpot-test-{user.id}-{amount}", amount=amount)
    db.add(order)
    db.commit()
    return order


def _short_wait_session():
    """잠금을 5초 기다리지 않고 0.5초만 기다리는 세션 (잠겨 있으면 바로 OperationalError)"""
    sess = SessionLocal()
    sess.connection().exec_driver_sql("PRAGMA busy_timeout = 500")
    return sess


def test_other_writes_work_while_waiting_for_toss(db):
    # 토스 승인 응답을 기다리는 동안 다른 회원의 쓰기 요청이 잠금 오류 없이 처리돼야 함
    payer = _user(db, "payer001@duksung.ac.kr", balance=0)
    other = _user(db, "other001@duksung.ac.kr", balance=0)
    order = _order(db, payer)
    other_write = {}

    async def slow_confirm(payment_key, order_id, amount):
        sess = _short_wait_session()
        try:
            wallet_service.change_balance(sess, other.id, 10000, LedgerType.CHARGE.value)
            sess.commit()
            other_write["ok"] = True
        except OperationalError as e:
            other_write["error"] = str(e)
        finally:
            sess.close()
        return {"status": "DONE"}

    sess_a = SessionLocal()
    try:
        asyncio.run(wallet_service.confirm_charge(
            sess_a, sess_a.get(User, payer.id), "pk_test", order.order_id, 30000, confirm=slow_confirm
        ))
    finally:
        sess_a.close()

    assert other_write == {"ok": True}
    db.expire_all()
    assert db.get(User, payer.id).balance == 30000
    assert db.get(User, other.id).balance == 10000
    assert db.get(PaymentOrder, order.id).status == PaymentStatus.DONE.value


def test_same_order_confirmed_twice_at_once_charges_once(db):
    # 승인 응답을 기다리는 사이 같은 주문의 성공 콜백이 한 번 더 와도 한 번만 충전
    payer = _user(db, "payer001@duksung.ac.kr", balance=0)
    order = _order(db, payer)
    calls, second = [], {}

    async def slow_confirm(payment_key, order_id, amount):
        calls.append(order_id)
        sess = _short_wait_session()
        try:
            await wallet_service.confirm_charge(sess, sess.get(User, payer.id), "pk_test", order_id, 30000, confirm=slow_confirm)
            second["result"] = "charged"
        except wallet_service.PaymentNotConfirmed as e:
            second["result"] = str(e)
        except OperationalError as e:
            second["result"] = f"locked: {e}"
        finally:
            sess.close()
        return {"status": "DONE"}

    sess_a = SessionLocal()
    try:
        asyncio.run(wallet_service.confirm_charge(
            sess_a, sess_a.get(User, payer.id), "pk_test", order.order_id, 30000, confirm=slow_confirm
        ))
    finally:
        sess_a.close()

    assert second == {"result": "이미 처리 중인 주문이에요"}
    assert len(calls) == 1
    db.expire_all()
    assert db.get(User, payer.id).balance == 30000
    assert db.scalar(select(func.count()).where(LedgerEntry.type == LedgerType.CHARGE.value)) == 1


def test_toss_reject_after_claim_marks_failed(db):
    payer = _user(db, "payer001@duksung.ac.kr", balance=0)
    order = _order(db, payer)

    async def reject(payment_key, order_id, amount):
        raise wallet_service.TossConfirmError("REJECT_CARD_COMPANY", "카드사에서 거절했어요")

    with pytest.raises(wallet_service.PaymentNotConfirmed):
        asyncio.run(wallet_service.confirm_charge(db, db.get(User, payer.id), "pk_test", order.order_id, 30000, confirm=reject))
    db.expire_all()
    assert db.get(PaymentOrder, order.id).status == PaymentStatus.FAILED.value
    assert db.get(User, payer.id).balance == 0


def test_join_same_pot_twice_at_once_second_is_cannot_join(db):
    # 처음 신청하는 팟에 두 번 동시에 신청: 두 번째 요청은 "아직 신청 없음"으로 본 뒤 저장하다 중복 제약에 걸림
    host = _user(db, "host1234@duksung.ac.kr")
    member = _user(db, "member01@duksung.ac.kr", balance=50000)
    pot = _pot(db, host)

    sess_a, sess_b = SessionLocal(), SessionLocal()
    try:
        pot_service.join_pot(sess_a, pot.id, sess_a.get(User, member.id), _form(12000))

        original_scalar = sess_b.scalar

        def scalar_before_a_committed(stmt, *args, **kwargs):
            # B가 A의 신청이 저장되기 전에 "기존 신청" 조회를 했던 상황
            if stmt.column_descriptions[0]["entity"] is Participation:
                return None
            return original_scalar(stmt, *args, **kwargs)

        sess_b.scalar = scalar_before_a_committed
        with pytest.raises(pot_service.CannotJoinPot):
            pot_service.join_pot(sess_b, pot.id, sess_b.get(User, member.id), _form(12000))
    finally:
        sess_a.close()
        sess_b.close()

    db.expire_all()
    assert db.get(User, member.id).balance == 50000 - 15000  # 한 번만 보관
    assert db.scalar(select(func.count()).where(Participation.user_id == member.id)) == 1
