"""주문 완료 처리(POST /pots/{pot_id}/order) 테스트"""
from sqlalchemy import select

from app.models import (
    LedgerEntry, LedgerType, OrderItem, Participation, ParticipationStatus, Pot, PotStatus, User,
)
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)

HOST = "host1234@duksung.ac.kr"


def _pot(client, db, accepted_total=10000):
    """총대 주문 14,000원 팟(목표 20,000원) + 확정 참여자 1명(주문 accepted_total) + 대기 참여자 1명(13,000P 보관)"""
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    post_form(client, "/pots", _valid_pot_form(title="주문 팟"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    for email, status, item in (
        ("accept01@duksung.ac.kr", ParticipationStatus.ACCEPTED.value, accepted_total),
        ("pending1@duksung.ac.kr", ParticipationStatus.PENDING.value, 10000),
    ):
        signup(client, school_email=email, nickname=email[:6])
        member = db.scalar(select(User).where(User.school_email == email))
        member.balance -= item + 3000
        part = Participation(
            pot_id=pot.id, user_id=member.id, item_total=item, held_amount=item + 3000, status=status,
        )
        db.add(part)
        db.flush()
        db.add(OrderItem(participation_id=part.id, name="마라탕", qty=1, price=item))
        db.commit()
    login(client, email=HOST)
    return pot


def _order(client, pot_id):
    return post_form(client, f"/pots/{pot_id}/order", {}, token_from="/pots/new")


def test_order_success_refunds_pending(client, db):
    pot = _pot(client, db)  # 14,000 + 10,000 = 24,000 ≥ 20,000
    res = _order(client, pot.id)
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/requests"

    db.expire_all()
    pot = db.get(Pot, pot.id)
    assert pot.status == PotStatus.ORDERED.value
    assert pot.ordered_at is not None

    pending_user = db.scalar(select(User).where(User.school_email == "pending1@duksung.ac.kr"))
    part = db.scalar(select(Participation).where(Participation.user_id == pending_user.id))
    assert part.status == ParticipationStatus.REFUNDED.value
    assert pending_user.balance == 100_000
    refund = db.scalar(
        select(LedgerEntry).where(
            LedgerEntry.user_id == pending_user.id, LedgerEntry.type == LedgerType.REFUND.value
        )
    )
    assert refund.amount == 13000 and refund.balance_after == 100_000

    # 확정 참여자는 그대로
    accepted_user = db.scalar(select(User).where(User.school_email == "accept01@duksung.ac.kr"))
    accepted = db.scalar(select(Participation).where(Participation.user_id == accepted_user.id))
    assert accepted.status == ParticipationStatus.ACCEPTED.value

    # 주문 완료 후 신청 관리 화면은 18 도착 알리기
    assert "주문 완료! 도착을 기다려요" in client.get(f"/pots/{pot.id}/requests").text

    # 두 번 누르면 400
    assert _order(client, pot.id).status_code == 400


def test_order_blocked_below_goal(client, db):
    pot = _pot(client, db, accepted_total=3000)  # 14,000 + 3,000 = 17,000 < 20,000
    assert _order(client, pot.id).status_code == 400
    db.expire_all()
    assert db.get(Pot, pot.id).status == PotStatus.RECRUITING.value


def test_order_permissions(client, db):
    assert client.post("/pots/1/order", data={}, follow_redirects=False).status_code in (303, 401, 403)
    pot = _pot(client, db)
    assert _order(client, 99999).status_code == 404
    login(client, email="accept01@duksung.ac.kr")
    assert _order(client, pot.id).status_code == 403


def test_manage_shows_host_fee_with_remainder(client, db):
    # 배송비 1,201원 ÷ 2명(총대 + 확정 1명) → 참여자 600원(내림), 총대 601원(차액 1원 포함)
    pot = _pot(client, db)
    pot.delivery_fee = 1201
    pot.free_delivery_min = None
    db.commit()
    db.expire_all()
    pot = db.get(Pot, pot.id)
    assert pot.fee_per_person == 600
    assert pot.host_fee_share == 601

    page = client.get(f"/pots/{pot.id}/requests").text
    assert "배송비 601원은 직접 결제해요" in page
    assert "+ 배송비 600원" in page
