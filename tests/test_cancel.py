"""팟 취소(/cancel) · 전액 환불(/refund-all) · 취소·환불 완료 화면(/canceled) 테스트"""
from datetime import datetime, timezone

from sqlalchemy import select

from app.models import (
    LedgerEntry, LedgerType, OrderItem, Participation, ParticipationStatus, Pot, PotStatus, User,
)
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)

HOST = "host1234@duksung.ac.kr"
MEMBER = "member12@duksung.ac.kr"
WAITER = "waiter12@duksung.ac.kr"


def _add_participation(db, pot, email, nickname, client, status, item_total, held):
    signup(client, school_email=email, nickname=nickname)
    member = db.scalar(select(User).where(User.school_email == email))
    member.balance -= held
    part = Participation(
        pot_id=pot.id, user_id=member.id, item_total=item_total, held_amount=held, status=status,
    )
    db.add(part)
    db.flush()
    db.add(OrderItem(participation_id=part.id, name="마라탕", qty=1, price=item_total))
    db.commit()
    return member, part


def _pot_with_members(client, db):
    """총대 팟 + 확정 참여자(13,000P 보관) + 대기 신청자(9,000P 보관)"""
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    post_form(client, "/pots", _valid_pot_form(title="취소할 팟"), token_from="/pots/new")
    pot = db.scalar(select(Pot))
    member, accepted = _add_participation(
        db, pot, MEMBER, "참여덕새", client, ParticipationStatus.ACCEPTED.value, 10000, 13000,
    )
    waiter, pending = _add_participation(
        db, pot, WAITER, "대기덕새", client, ParticipationStatus.PENDING.value, 6000, 9000,
    )
    return pot, member, accepted, waiter, pending


def test_cancel_page_shows_refund_total(client, db):
    pot, *_ = _pot_with_members(client, db)
    login(client, email=HOST)

    res = client.get(f"/pots/{pot.id}/cancel")
    assert res.status_code == 200
    assert "팟을 취소할까요?" in res.text
    assert "확정 · 참여덕새" in res.text
    assert "신청 대기 · 대기덕새" in res.text
    assert "22,000P" in res.text  # 13,000 + 9,000 (총대 몫 제외)
    assert f'action="/pots/{pot.id}/cancel"' in res.text

    # 신청 관리 화면에서 취소 화면으로 갈 수 있음
    assert f'href="/pots/{pot.id}/cancel"' in client.get(f"/pots/{pot.id}/requests").text


def test_cancel_pot_refunds_everyone(client, db):
    pot, member, accepted, waiter, pending = _pot_with_members(client, db)
    login(client, email=HOST)

    res = post_form(client, f"/pots/{pot.id}/cancel", {}, token_from=f"/pots/{pot.id}/cancel")
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/canceled"

    db.expire_all()
    assert pot.status == PotStatus.CANCELED.value
    assert accepted.status == ParticipationStatus.REFUNDED.value
    assert pending.status == ParticipationStatus.REFUNDED.value
    host_part = next(p for p in pot.participations if p.is_host)
    assert host_part.status == ParticipationStatus.CANCELED.value
    assert member.balance == 100000
    assert waiter.balance == 100000

    entries = db.scalars(
        select(LedgerEntry).where(LedgerEntry.pot_id == pot.id, LedgerEntry.type == LedgerType.REFUND.value)
    ).all()
    assert sorted(e.amount for e in entries) == [9000, 13000]  # 환불은 +

    # 총대 화면: 돌려준 합계
    page = client.get(f"/pots/{pot.id}/canceled").text
    assert "팟을 취소했어요" in page
    assert "22,000P" in page
    assert "총대가 주문 전에 팟을 취소했어요" in page
    # 취소된 팟의 신청 관리는 취소 완료 화면으로
    res = client.get(f"/pots/{pot.id}/requests", follow_redirects=False)
    assert res.headers["location"] == f"/pots/{pot.id}/canceled"

    # 참여자 화면: 내가 돌려받은 포인트, 내 신청 보기는 취소 완료 화면으로
    login(client, email=MEMBER)
    page = client.get(f"/pots/{pot.id}/canceled").text
    assert "취소할 팟 팟이 취소됐어요" in page
    assert "13,000P" in page
    assert "100,000P" in page
    res = client.get(f"/pots/{pot.id}/joined", follow_redirects=False)
    assert res.headers["location"] == f"/pots/{pot.id}/canceled"


def test_cancel_pot_rules(client, db):
    pot, *_ = _pot_with_members(client, db)

    # 총대가 아니면 403
    login(client, email=MEMBER)
    res = post_form(client, f"/pots/{pot.id}/cancel", {}, token_from="/pots/new")
    assert res.status_code == 403
    assert client.get(f"/pots/{pot.id}/cancel").status_code == 403

    # 주문 뒤에는 400
    login(client, email=HOST)
    pot.status = PotStatus.ORDERED.value
    pot.ordered_at = datetime.now(timezone.utc)
    db.commit()
    assert client.get(f"/pots/{pot.id}/cancel").status_code == 400
    res = post_form(client, f"/pots/{pot.id}/cancel", {}, token_from="/pots/new")
    assert res.status_code == 400

    assert post_form(client, "/pots/99999/cancel", {}, token_from="/pots/new").status_code == 404


def test_refund_all_on_hold(client, db):
    pot, member, accepted, waiter, pending = _pot_with_members(client, db)
    # 대기 신청은 주문 때 이미 환불됐다고 가정, 확정 참여자는 수령 확인까지 한 뒤 문제 신고로 보류
    waiter.balance += 9000
    pending.status = ParticipationStatus.REFUNDED.value
    accepted.status = ParticipationStatus.CONFIRMED.value
    pot.status = PotStatus.ON_HOLD.value
    pot.ordered_at = datetime.now(timezone.utc)
    db.commit()

    # 총대가 아니면 403
    login(client, email=MEMBER)
    assert post_form(client, f"/pots/{pot.id}/refund-all", {}, token_from="/pots/new").status_code == 403

    login(client, email=HOST)
    res = post_form(client, f"/pots/{pot.id}/refund-all", {}, token_from="/pots/new")
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/canceled"

    db.expire_all()
    assert pot.status == PotStatus.CANCELED.value
    assert accepted.status == ParticipationStatus.REFUNDED.value
    assert member.balance == 100000
    assert waiter.balance == 100000  # 이미 환불된 신청은 다시 환불하지 않음

    login(client, email=MEMBER)
    page = client.get(f"/pots/{pot.id}/canceled").text
    assert "정산 보류 중에 총대가 전액 환불했어요" in page

    # 보류 중이 아니면 400
    login(client, email=HOST)
    assert post_form(client, f"/pots/{pot.id}/refund-all", {}, token_from="/pots/new").status_code == 400


def test_canceled_page_for_own_leave_and_active(client, db):
    pot, member, accepted, waiter, pending = _pot_with_members(client, db)

    # 아직 진행 중인 신청이면 내 신청 화면으로
    login(client, email=MEMBER)
    res = client.get(f"/pots/{pot.id}/canceled", follow_redirects=False)
    assert res.headers["location"] == f"/pots/{pot.id}/joined"

    # 대기 신청자가 직접 취소
    login(client, email=WAITER)
    res = post_form(client, f"/pots/{pot.id}/leave", {}, token_from=f"/pots/{pot.id}/leave")
    assert res.headers["location"] == f"/pots/{pot.id}/canceled"
    page = client.get(f"/pots/{pot.id}/canceled").text
    assert "신청을 취소했어요" in page
    assert "9,000P" in page

    # 취소되지 않은 팟의 총대는 상세로
    login(client, email=HOST)
    res = client.get(f"/pots/{pot.id}/canceled", follow_redirects=False)
    assert res.headers["location"] == f"/pots/{pot.id}"
