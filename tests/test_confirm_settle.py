"""수령 확인 처리(POST /pots/{pot_id}/confirm) 및 전원 확인 시 자동 정산 테스트"""
from datetime import datetime, timezone

from sqlalchemy import select

from app.models import (
    LedgerEntry, LedgerType, OrderItem, Participation, ParticipationStatus, Pot, PotStatus, User,
)
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)

HOST = "host1234@duksung.ac.kr"


def _pot_with_members(client, db, count=2, status=PotStatus.ARRIVED.value):
    """총대 주문 14,000원 + 참여자 count명(각 주문 10,000원, 13,000P 보관). 배송비 3,000원, 무료배달 30,000원"""
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    post_form(client, "/pots", _valid_pot_form(title="정산 팟"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    emails = []
    for i in range(count):
        email = f"member{i:03d}@duksung.ac.kr"
        signup(client, school_email=email, nickname=f"참여{i}")
        member = db.scalar(select(User).where(User.school_email == email))
        member.balance -= 13000
        part = Participation(
            pot_id=pot.id, user_id=member.id, item_total=10000, held_amount=13000,
            status=ParticipationStatus.ACCEPTED.value,
        )
        db.add(part)
        db.flush()
        db.add(OrderItem(participation_id=part.id, name="마라탕", qty=1, price=10000))
        db.commit()  # 다음 회원가입 요청과 SQLite 쓰기 잠금이 겹치지 않게 바로 커밋
        emails.append(email)
    now = datetime.now(timezone.utc)
    pot.status = status
    pot.ordered_at = now
    pot.arrived_at = now if status == PotStatus.ARRIVED.value else None
    db.commit()
    return pot, emails


def _confirm(client, pot_id):
    return post_form(client, f"/pots/{pot_id}/confirm", {}, token_from="/pots/new")


def _my_part(db, pot_id, email):
    user = db.scalar(select(User).where(User.school_email == email))
    return db.scalar(
        select(Participation).where(Participation.pot_id == pot_id, Participation.user_id == user.id)
    )


def test_confirm_requires_login_and_404(client, db):
    assert client.post("/pots/1/confirm", data={}, follow_redirects=False).status_code in (303, 401, 403)

    pot, _ = _pot_with_members(client, db)
    assert _confirm(client, 99999).status_code == 404

    signup(client, school_email="other123@duksung.ac.kr", nickname="구경덕새")
    login(client, email="other123@duksung.ac.kr")
    assert _confirm(client, pot.id).status_code == 404


def test_confirm_blocks_wrong_state_and_host(client, db):
    pot, emails = _pot_with_members(client, db, status=PotStatus.ORDERED.value)
    login(client, email=emails[0])
    assert _confirm(client, pot.id).status_code == 400  # 아직 도착 전
    assert _my_part(db, pot.id, emails[0]).status == ParticipationStatus.ACCEPTED.value

    login(client, email=HOST)
    assert _confirm(client, pot.id).status_code == 400  # 총대는 수령 확인 대상 아님


def test_partial_confirm_does_not_settle(client, db):
    pot, emails = _pot_with_members(client, db, count=2)
    login(client, email=emails[0])
    res = _confirm(client, pot.id)
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/confirmed"

    db.expire_all()
    part = _my_part(db, pot.id, emails[0])
    assert part.status == ParticipationStatus.CONFIRMED.value
    assert part.confirmed_at is not None
    assert db.get(Pot, pot.id).status == PotStatus.ARRIVED.value
    assert db.scalar(select(LedgerEntry).where(LedgerEntry.type == LedgerType.SETTLE.value)) is None

    # 같은 사람이 다시 확인하면 400
    assert _confirm(client, pot.id).status_code == 400

    page = client.get(f"/pots/{pot.id}/confirmed")
    assert "돌려받을 보관 포인트" in page.text


def test_all_confirm_settles_with_ledger(client, db):
    # 확정 합계 14,000 + 10,000 × 2 = 34,000원 ≥ 무료배달 30,000원 → 배송비 0원
    pot, emails = _pot_with_members(client, db, count=2)
    for email in emails:
        login(client, email=email)
        assert _confirm(client, pot.id).status_code == 303

    db.expire_all()
    pot = db.get(Pot, pot.id)
    assert pot.status == PotStatus.SETTLED.value
    assert all(p.status == ParticipationStatus.SETTLED.value for p in pot.accepted)
    assert all(p.fee_share == 0 for p in pot.accepted)

    # 참여자: 13,000 보관 - 10,000 주문 - 0 배송비 = 3,000P 환불 (+)
    for email in emails:
        member = db.scalar(select(User).where(User.school_email == email))
        assert member.balance == 100_000 - 13000 + 3000
        refund = db.scalar(
            select(LedgerEntry).where(
                LedgerEntry.user_id == member.id, LedgerEntry.type == LedgerType.REFUND.value
            )
        )
        assert refund.amount == 3000 and refund.balance_after == member.balance

    # 총대: 참여자 주문 20,000P 입금 (+)
    host = db.scalar(select(User).where(User.school_email == HOST))
    assert host.balance == 100_000 + 20000
    settle = db.scalar(select(LedgerEntry).where(LedgerEntry.type == LedgerType.SETTLE.value))
    assert settle.user_id == host.id
    assert settle.amount == 20000 and settle.balance_after == host.balance

    page = client.get(f"/pots/{pot.id}/confirmed")
    assert "총대덕새님에게 정산됐어요" in page.text


def test_single_member_settle_splits_delivery_fee(client, db):
    # 확정 합계 24,000원 < 30,000원 → 배송비 3,000원 ÷ 2명(총대 포함) = 1,500P
    pot, emails = _pot_with_members(client, db, count=1)
    login(client, email=emails[0])
    _confirm(client, pot.id)

    db.expire_all()
    member = db.scalar(select(User).where(User.school_email == emails[0]))
    host = db.scalar(select(User).where(User.school_email == HOST))
    assert member.balance == 100_000 - 13000 + 1500
    assert host.balance == 100_000 + 11500
    assert _my_part(db, pot.id, emails[0]).fee_share == 1500


def _settle_with_fee(client, db, count, delivery_fee, held_amount):
    """배송비를 바꾸고(무료배달 기준 없음) 참여자 보관 포인트를 held_amount로 맞춘 뒤 전원 수령 확인"""
    pot, emails = _pot_with_members(client, db, count=count)
    pot.delivery_fee = delivery_fee
    pot.free_delivery_min = None
    for email in emails:
        member = db.scalar(select(User).where(User.school_email == email))
        member.balance = 100_000 - held_amount
        _my_part(db, pot.id, email).held_amount = held_amount
    db.commit()
    for email in emails:
        login(client, email=email)
        assert _confirm(client, pot.id).status_code == 303
    db.expire_all()
    return pot, emails


def test_settle_fee_rounds_down_host_pays_remainder(client, db):
    # 배송비 1,201원 ÷ 2명(총대 포함) = 600P (내림), 남는 1원은 총대 부담
    pot, emails = _settle_with_fee(client, db, count=1, delivery_fee=1201, held_amount=11201)
    member = db.scalar(select(User).where(User.school_email == emails[0]))
    host = db.scalar(select(User).where(User.school_email == HOST))
    assert _my_part(db, pot.id, emails[0]).fee_share == 600
    refund = db.scalar(
        select(LedgerEntry).where(LedgerEntry.user_id == member.id, LedgerEntry.type == LedgerType.REFUND.value)
    )
    assert refund.amount == 601
    assert member.balance == 100_000 - 11201 + 601
    assert host.balance == 100_000 + 10600


def test_settle_fee_divides_evenly(client, db):
    # 배송비 1,200원 ÷ 2명 = 600P, 나누어떨어지므로 총대 추가 부담 없음
    pot, emails = _settle_with_fee(client, db, count=1, delivery_fee=1200, held_amount=11200)
    host = db.scalar(select(User).where(User.school_email == HOST))
    assert _my_part(db, pot.id, emails[0]).fee_share == 600
    assert host.balance == 100_000 + 10600


def test_settle_fee_three_people_rounds_down(client, db):
    # 배송비 1,000원 ÷ 3명(총대 포함) = 333P (내림), 남는 1원은 총대 부담
    pot, emails = _settle_with_fee(client, db, count=2, delivery_fee=1000, held_amount=11000)
    for email in emails:
        assert _my_part(db, pot.id, email).fee_share == 333
        member = db.scalar(select(User).where(User.school_email == email))
        assert member.balance == 100_000 - 11000 + (11000 - 10000 - 333)
    host = db.scalar(select(User).where(User.school_email == HOST))
    assert host.balance == 100_000 + (10000 + 333) * 2
