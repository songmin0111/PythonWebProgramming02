"""참여 신청 수정·취소 테스트"""
from sqlalchemy import select

from app.models import OrderItem, Participation, ParticipationStatus, Pot, User
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)


# ---------- 7. 참여 신청 수정·취소 및 보관 포인트 환불 ----------
def test_edit_participation_pending_and_block_non_pending(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="수정 테스트 팟", goal_amount="20000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    member.balance -= 13000

    part = Participation(
        pot_id=pot.id,
        user_id=member.id,
        item_total=10000,
        held_amount=13000,
        request_note="기존 요청",
        link="https://example.com/old",
        status=ParticipationStatus.PENDING.value,
    )
    db.add(part)
    db.flush()
    db.add(OrderItem(participation_id=part.id, name="기존 메뉴", qty=1, price=10000))
    db.commit()
    db.refresh(part)

    # 수정 화면(GET /pots/{pot_id}/join/edit) 조회
    edit_page = client.get(f"/pots/{pot.id}/join/edit")
    assert edit_page.status_code == 200

    # PENDING 상태에서 주문 항목·요청사항·상품 링크 수정 (10,000원 -> 8,000원, 보류 13,000P -> 11,000P, 2,000P 환불)
    res = post_form(
        client,
        f"/pots/{pot.id}/join/edit",
        {
            "item_name": ["새 메뉴"],
            "item_qty": ["1"],
            "item_price": ["8000"],
            "request_note": "새 요청사항",
            "link": "https://example.com/new",
        },
        token_from=f"/pots/{pot.id}/join/edit",
    )
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/joined"

    db.refresh(part)
    db.refresh(member)
    items = list(db.scalars(select(OrderItem).where(OrderItem.participation_id == part.id)).all())
    assert part.item_total == 8000
    assert part.held_amount == 11000
    assert part.request_note == "새 요청사항"
    assert part.link == "https://example.com/new"
    assert len(items) == 1
    assert items[0].name == "새 메뉴"
    assert member.balance == 89000

    # 총대가 수락(ACCEPTED)한 이후에는 수정 차단(400)
    part.status = ParticipationStatus.ACCEPTED.value
    db.commit()

    blocked_res = post_form(
        client,
        f"/pots/{pot.id}/join/edit",
        {
            "item_name": ["수락 후 수정 시도"],
            "item_qty": ["1"],
            "item_price": ["9000"],
            "request_note": "",
            "link": "",
        },
        token_from="/pots/new",
    )
    assert blocked_res.status_code == 400


def test_cancel_participation_refunds_held_points_and_writes_refund_ledger(client, db):
    from app.models import LedgerEntry, LedgerType

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="취소 환불 테스트 팟", goal_amount="30000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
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

    # 취소 확인 화면(GET /pots/{pot_id}/leave) 조회
    leave_page = client.get(f"/pots/{pot.id}/leave")
    assert leave_page.status_code == 200

    # 신청 취소(POST /pots/{pot_id}/leave) -> CANCELED + 보관 포인트 환불 + REFUND 원장 기록
    res = post_form(
        client,
        f"/pots/{pot.id}/leave",
        {},
        token_from=f"/pots/{pot.id}/leave",
    )
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/canceled"

    db.refresh(part)
    db.refresh(member)
    assert part.status == ParticipationStatus.CANCELED.value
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


def test_join_edit_shows_shortage_when_points_short(client, db):
    # 신청 수정으로 더 맡길 포인트(5,000P)가 잔액(1,000P)보다 많으면 400 + 잔액 부족 안내 (부족 4,000P)
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    member.balance = 1000
    part = Participation(
        pot_id=pot.id, user_id=member.id, item_total=10000, held_amount=13000,
        status=ParticipationStatus.PENDING.value,
    )
    db.add(part)
    db.flush()
    db.add(OrderItem(participation_id=part.id, name="기존 메뉴", qty=1, price=10000))
    db.commit()

    res = post_form(
        client,
        f"/pots/{pot.id}/join/edit",
        {"item_name": ["큰 메뉴"], "item_qty": ["1"], "item_price": ["15000"], "request_note": "", "link": ""},
        token_from=f"/pots/{pot.id}/join/edit",
    )
    assert res.status_code == 400
    assert "잔액이 부족해요" in res.text
    assert "사용 가능 1,000P · 보관에 5,000P가 필요해요" in res.text

    db.expire_all()
    assert db.get(Participation, part.id).held_amount == 13000
    assert db.get(User, member.id).balance == 1000
