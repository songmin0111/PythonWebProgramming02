"""#53 마감 지난 팟 자동 환불 · 끝난 팟 홈 목록에서 빼기 테스트"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models import LedgerEntry, LedgerType, Participation, ParticipationStatus, Pot, PotStatus, User
from app.services import pots as pot_service
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)

HOST = "host1234@duksung.ac.kr"
MEMBER = "member12@duksung.ac.kr"


def _host_pot(client, db, **overrides):
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    post_form(client, "/pots", _valid_pot_form(**overrides), token_from="/pots/new")
    return db.scalar(select(Pot).order_by(Pot.id.desc()))


def _member_joins(client, db, pot):
    """참여자가 가입·로그인 후 신청 (대기 상태, 포인트 맡김)"""
    signup(client, school_email=MEMBER, nickname="참여덕새")
    login(client, email=MEMBER)
    member = db.scalar(select(User).where(User.school_email == MEMBER))
    before = member.balance
    res = post_form(client, f"/pots/{pot.id}/join",
                    {"item_name": ["마라탕"], "item_qty": ["1"], "item_price": ["3000"]})
    assert res.status_code == 303
    db.expire_all()
    return member, before


def _pass_deadline(db, pot):
    pot.deadline = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()


def _refunds(db, pot):
    return db.scalar(select(func.count()).select_from(LedgerEntry).where(
        LedgerEntry.pot_id == pot.id, LedgerEntry.type == LedgerType.REFUND.value))


# ---------- 마감 지난 팟 자동 취소·환불 ----------
def test_overdue_pot_below_goal_is_canceled_and_refunded_once(client, db):
    pot = _host_pot(client, db)  # 총대 14,000원 < 목표 20,000원
    member, before = _member_joins(client, db, pot)
    assert member.balance < before  # 신청하면서 포인트를 맡김
    _pass_deadline(db, pot)

    client.get("/pots")  # 페이지를 열 때 확인
    client.get("/pots")  # 다시 열어도 한 번만 환불
    db.expire_all()

    assert pot.status == PotStatus.CANCELED.value
    assert member.balance == before
    assert _refunds(db, pot) == 1
    statuses = {p.user_id: p.status for p in pot.participations}
    assert statuses[member.id] == ParticipationStatus.REFUNDED.value
    assert statuses[pot.host_id] == ParticipationStatus.CANCELED.value


def test_overdue_pot_accepted_member_is_refunded(client, db):
    pot = _host_pot(client, db)
    member, before = _member_joins(client, db, pot)
    part = db.scalar(select(Participation).where(Participation.user_id == member.id))
    part.status = ParticipationStatus.ACCEPTED.value  # 수락됐지만 합계 17,000원 < 20,000원
    db.commit()
    _pass_deadline(db, pot)

    assert pot_service.expire_overdue_pots(db) == [pot.id]
    db.expire_all()
    assert member.balance == before
    assert part.status == ParticipationStatus.REFUNDED.value


def test_overdue_pot_that_met_goal_is_kept(client, db):
    pot = _host_pot(client, db, goal_amount="14000")  # 총대 혼자 목표 달성
    _pass_deadline(db, pot)

    assert pot_service.expire_overdue_pots(db) == []
    db.expire_all()
    assert pot.status == PotStatus.RECRUITING.value


def test_pot_before_deadline_is_kept(client, db):
    pot = _host_pot(client, db)
    assert pot_service.expire_overdue_pots(db) == []
    db.expire_all()
    assert pot.status == PotStatus.RECRUITING.value


@pytest.mark.parametrize("status", [PotStatus.ORDERED.value, PotStatus.ARRIVED.value, PotStatus.ON_HOLD.value])
def test_overdue_pot_after_order_is_kept(client, db, status):
    pot = _host_pot(client, db)
    pot.status = status
    _pass_deadline(db, pot)

    assert pot_service.expire_overdue_pots(db) == []
    db.expire_all()
    assert pot.status == status


def test_canceled_page_shows_deadline_reason(client, db):
    pot = _host_pot(client, db)
    _member_joins(client, db, pot)
    _pass_deadline(db, pot)

    res = client.get(f"/pots/{pot.id}/canceled")  # 참여자로 로그인한 상태
    assert res.status_code == 200
    assert "마감까지 목표 금액이 모이지 않았어요" in res.text

    login(client, email=HOST)
    res = client.get(f"/pots/{pot.id}/canceled")
    assert "마감까지 목표 금액이 모이지 않았어요" in res.text


def test_host_cancel_keeps_host_reason(client, db):
    pot = _host_pot(client, db)
    post_form(client, f"/pots/{pot.id}/cancel", {})
    res = client.get(f"/pots/{pot.id}/canceled")
    assert "총대가 주문 전에 팟을 취소했어요" in res.text


# ---------- 끝난 팟 홈 목록에서 빼기 ----------
@pytest.mark.parametrize("status", [PotStatus.SETTLED.value, PotStatus.CANCELED.value])
def test_finished_pot_hidden_from_list_but_detail_opens(client, db, status):
    pot = _host_pot(client, db, title="끝난 팟")
    pot.status = status
    db.commit()

    assert "끝난 팟" not in client.get("/pots").text
    assert "끝난 팟" not in client.get("/pots?q=끝난").text
    res = client.get(f"/pots/{pot.id}")
    assert res.status_code == 200
    assert "끝난 팟" in res.text


@pytest.mark.parametrize("status", [PotStatus.RECRUITING.value, PotStatus.ORDERED.value,
                                    PotStatus.ARRIVED.value, PotStatus.ON_HOLD.value])
def test_ongoing_pot_stays_in_list(client, db, status):
    pot = _host_pot(client, db, title="진행 중 팟")
    pot.status = status
    db.commit()
    assert "진행 중 팟" in client.get("/pots").text
