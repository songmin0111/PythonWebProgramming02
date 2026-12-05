"""총대 신청 관리 화면, 신청 수락·거절 테스트"""
from sqlalchemy import select

from app.models import Participation, ParticipationStatus, Pot, User
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)


# ---------- 6. 총대 신청 수락·거절 및 보류 포인트 환불 ----------
def test_host_requests_pages_and_non_host_forbidden(client, db):
    from app.models import LedgerEntry

    _ = LedgerEntry  # 모델 임포트 확인용

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="떡볶이 팟", goal_amount="20000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    part = Participation(
        pot_id=pot.id,
        user_id=member.id,
        item_total=10000,
        held_amount=13000,
        request_note="덜 맵게 해주세요",
        status=ParticipationStatus.PENDING.value,
    )
    db.add(part)
    db.commit()
    db.refresh(part)

    # 비총대 접근 시 403
    login(client, email="member12@duksung.ac.kr")
    assert client.get(f"/pots/{pot.id}/requests").status_code == 403
    assert client.get(f"/pots/{pot.id}/requests/{part.id}").status_code == 403

    # 총대 로그인 후 신청 관리 및 신청 확인 화면 정상 조회
    login(client, email="host1234@duksung.ac.kr")
    manage_res = client.get(f"/pots/{pot.id}/requests")
    assert manage_res.status_code == 200
    assert "참여덕새" in manage_res.text

    detail_res = client.get(f"/pots/{pot.id}/requests/{part.id}")
    assert detail_res.status_code == 200
    assert "참여덕새" in detail_res.text
    assert "덜 맵게 해주세요" in detail_res.text


def test_accept_participation_records_recruited_at_and_blocks_non_pending(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    # 총대 주문 14,000원, 목표 금액 20,000원 -> 참여자 10,000원 수락 시 24,000원으로 목표 달성
    post_form(
        client,
        "/pots",
        _valid_pot_form(
            title="목표 달성 테스트 팟",
            goal_amount="20000",
            delivery_fee="3000",
            item_name=["엽떡"],
            item_qty=["1"],
            item_price=["14000"],
        ),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))
    # 목표 금액을 채우기 전이라 모집 완료 시각은 비어 있음
    assert pot.recruited_at is None

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    part = Participation(
        pot_id=pot.id,
        user_id=member.id,
        item_total=10000,
        held_amount=13000,
        status=ParticipationStatus.PENDING.value,
    )
    db.add(part)
    db.commit()
    db.refresh(part)
    db.refresh(pot)
    assert part.status == ParticipationStatus.PENDING.value

    # 총대가 신청 수락
    login(client, email="host1234@duksung.ac.kr")
    res = post_form(
        client,
        f"/pots/{pot.id}/requests/{part.id}/accept",
        {},
        token_from=f"/pots/{pot.id}/requests/{part.id}",
    )
    assert res.status_code == 303

    db.refresh(part)
    db.refresh(pot)
    assert part.status == ParticipationStatus.ACCEPTED.value
    assert pot.recruited_at is not None

    # 이미 ACCEPTED된 신청을 다시 수락하거나 거절하려 하면 400
    assert (
        post_form(
            client,
            f"/pots/{pot.id}/requests/{part.id}/accept",
            {},
            token_from=f"/pots/{pot.id}/requests/{part.id}",
        ).status_code
        == 400
    )
    assert (
        post_form(
            client,
            f"/pots/{pot.id}/requests/{part.id}/reject",
            {"reason": "기타"},
            token_from=f"/pots/{pot.id}/requests/{part.id}",
        ).status_code
        == 400
    )


def test_reject_participation_refunds_held_points_and_writes_refund_ledger(client, db):
    from app.models import LedgerEntry, LedgerType

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="거절 환불 테스트 팟", goal_amount="30000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    held = 13000
    member.balance -= held
    before_balance = member.balance  # 87,000P

    part = Participation(
        pot_id=pot.id,
        user_id=member.id,
        item_total=10000,
        held_amount=held,
        status=ParticipationStatus.PENDING.value,
    )
    db.add(part)
    db.commit()
    db.refresh(part)

    # 총대가 거절 사유와 함께 신청 거절
    login(client, email="host1234@duksung.ac.kr")
    res = post_form(
        client,
        f"/pots/{pot.id}/requests/{part.id}/reject",
        {"reason": "메뉴 품절"},
        token_from=f"/pots/{pot.id}/requests/{part.id}",
    )
    assert res.status_code == 303

    db.refresh(part)
    db.refresh(member)
    assert part.status == ParticipationStatus.REJECTED.value
    assert part.reject_reason == "메뉴 품절"
    assert member.balance == before_balance + held  # 100,000P 복구

    refund_entry = db.scalar(
        select(LedgerEntry).where(
            LedgerEntry.user_id == member.id,
            LedgerEntry.pot_id == pot.id,
            LedgerEntry.type == LedgerType.REFUND.value,
        )
    )
    assert refund_entry is not None
    assert refund_entry.amount == held
    assert refund_entry.balance_after == member.balance
