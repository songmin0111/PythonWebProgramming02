"""참여 신청 제출·재신청·잔액 부족, 신청 현황 화면 테스트"""
from sqlalchemy import select

from app.models import OrderItem, Participation, ParticipationStatus, Pot, User
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)


# ---------- 8. 참여 신청 제출 및 재신청 / 잔액 부족 ----------
def test_join_pot_success_and_writes_hold_ledger(client, db):
    from app.models import LedgerEntry, LedgerType

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="참여 신청 팟", goal_amount="25000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")

    get_res = client.get(f"/pots/{pot.id}/join")
    assert get_res.status_code == 200

    res = post_form(
        client,
        f"/pots/{pot.id}/join",
        {
            "item_name": ["마라샹궈"],
            "item_qty": ["1"],
            "item_price": ["15000"],
            "request_note": "덜 맵게 해주세요",
            "link": "https://example.com/item",
        },
        token_from=f"/pots/{pot.id}/join",
    )
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/joined"

    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    part = db.scalar(
        select(Participation).where(
            Participation.pot_id == pot.id,
            Participation.user_id == member.id,
        )
    )
    assert part is not None
    assert part.status == ParticipationStatus.PENDING.value
    assert part.item_total == 15000
    assert part.held_amount == 18000  # 15,000 + 배송비 3,000
    assert part.request_note == "덜 맵게 해주세요"
    assert part.link == "https://example.com/item"

    items = list(db.scalars(select(OrderItem).where(OrderItem.participation_id == part.id)).all())
    assert len(items) == 1
    assert items[0].name == "마라샹궈"

    db.refresh(member)
    assert member.balance == 82000  # 100,000 - 18,000

    hold_entry = db.scalar(
        select(LedgerEntry).where(
            LedgerEntry.user_id == member.id,
            LedgerEntry.pot_id == pot.id,
            LedgerEntry.type == LedgerType.HOLD.value,
        )
    )
    assert hold_entry is not None
    assert hold_entry.amount == -18000  # 잔액이 줄어드므로 음수
    assert hold_entry.balance_after == 82000


def test_join_pot_reapply_after_canceled_and_block_duplicate(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="재신청 테스트 팟", goal_amount="25000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))

    part = Participation(
        pot_id=pot.id,
        user_id=member.id,
        item_total=10000,
        held_amount=13000,
        reject_reason="이전 거절 사유",
        status=ParticipationStatus.CANCELED.value,
    )
    db.add(part)
    db.flush()
    db.add(OrderItem(participation_id=part.id, name="옛날 메뉴", qty=1, price=10000))
    db.commit()
    db.refresh(part)

    # CANCELED 이력이 있어도 재신청 가능 -> PENDING 복귀, reject_reason 초기화, 기존 주문 교체
    res = post_form(
        client,
        f"/pots/{pot.id}/join",
        {
            "item_name": ["새 주문 메뉴"],
            "item_qty": ["1"],
            "item_price": ["12000"],
            "request_note": "",
            "link": "",
        },
        token_from=f"/pots/{pot.id}/join",
    )
    assert res.status_code == 303

    parts = list(
        db.scalars(
            select(Participation).where(
                Participation.pot_id == pot.id,
                Participation.user_id == member.id,
            )
        ).all()
    )
    assert len(parts) == 1  # (pot_id, user_id) UNIQUE 유지하며 기존 행 갱신
    db.refresh(part)
    assert part.status == ParticipationStatus.PENDING.value
    assert part.reject_reason is None
    assert part.item_total == 12000
    assert part.held_amount == 15000

    items = list(db.scalars(select(OrderItem).where(OrderItem.participation_id == part.id)).all())
    assert len(items) == 1
    assert items[0].name == "새 주문 메뉴"

    # PENDING 상태에서 중복 재신청 시 400 차단
    dup_res = post_form(
        client,
        f"/pots/{pot.id}/join",
        {
            "item_name": ["중복 메뉴"],
            "item_qty": ["1"],
            "item_price": ["12000"],
            "request_note": "",
            "link": "",
        },
        token_from="/pots/new",
    )
    assert dup_res.status_code == 400


def test_join_pot_insufficient_balance_shows_shortage_without_side_effects(client, db):
    from app.models import LedgerEntry

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="잔액 부족 테스트 팟", goal_amount="25000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    member.balance = 10000  # 필요 포인트 15,000P(12,000 + 3,000) -> shortage 5,000P
    db.commit()

    res = post_form(
        client,
        f"/pots/{pot.id}/join",
        {
            "item_name": ["비싼 메뉴"],
            "item_qty": ["1"],
            "item_price": ["12000"],
            "request_note": "",
            "link": "",
        },
        token_from=f"/pots/{pot.id}/join",
    )
    assert res.status_code == 400
    assert "5,000P" in res.text

    db.refresh(member)
    assert member.balance == 10000
    assert db.scalar(select(Participation).where(Participation.pot_id == pot.id, Participation.user_id == member.id)) is None
    assert db.scalar(select(LedgerEntry).where(LedgerEntry.user_id == member.id, LedgerEntry.pot_id == pot.id)) is None


    
# ---------- 9. 참여 신청 완료 및 내 신청 현황 화면 (/pots/{pot_id}/joined) ----------
def test_pot_joined_page_requires_login_and_404_cases(client, db):
    # 1) 비로그인 접근 시 로그인 페이지로 리다이렉트 (303)
    res_unauth = client.get("/pots/1/joined", follow_redirects=False)
    assert res_unauth.status_code == 303
    assert "/login" in res_unauth.headers["location"]

    # 총대 팟 생성
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="현황 404 테스트 팟", goal_amount="25000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    # 2) 존재하지 않는 팟 조회 시 404
    assert client.get("/pots/99999/joined").status_code == 404

    # 3) 참여 신청 내역이 없는 회원이 조회 시 404
    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
    assert client.get(f"/pots/{pot.id}/joined").status_code == 404


def test_pot_joined_page_renders_pending_accepted_and_rejected(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="상태별 현황 팟", goal_amount="25000", delivery_fee="3000"),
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
        status=ParticipationStatus.PENDING.value,
    )
    db.add(part)
    db.flush()
    db.add(OrderItem(participation_id=part.id, name="마라탕", qty=1, price=10000))
    db.commit()
    db.refresh(part)

    # 1) PENDING (수락 대기)
    res_pending = client.get(f"/pots/{pot.id}/joined")
    assert res_pending.status_code == 200
    assert "신청했어요" in res_pending.text
    assert "수락 대기" in res_pending.text
    assert "마라탕" in res_pending.text

    # 2) ACCEPTED (수락됨)
    part.status = ParticipationStatus.ACCEPTED.value
    db.commit()

    res_accepted = client.get(f"/pots/{pot.id}/joined")
    assert res_accepted.status_code == 200
    assert "수락됐어요!" in res_accepted.text
    assert "총대덕새" in res_accepted.text
    assert "진행 상황 보기" in res_accepted.text

    # 3) REJECTED (거절됨 + 거절 사유 + 환불 후 사용 가능 포인트)
    member.balance += 13000  # 환불 반영 후 100,000P
    part.status = ParticipationStatus.REJECTED.value
    part.reject_reason = "메뉴 품절"
    db.commit()

    res_rejected = client.get(f"/pots/{pot.id}/joined")
    assert res_rejected.status_code == 200
    assert "신청이 거절됐어요" in res_rejected.text
    assert "메뉴 품절" in res_rejected.text
    assert "100,000P" in res_rejected.text
    assert "다시 신청하기" in res_rejected.text
