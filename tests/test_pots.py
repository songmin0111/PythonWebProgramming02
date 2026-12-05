"""공동구매 팟 목록·검색·필터 및 팟 만들기 테스트"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import OrderItem, Participation, ParticipationStatus, Pot, PotStatus, User
from tests.conftest import login, post_form, signup

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "app" / "templates"


@pytest.fixture(autouse=True)
def ensure_pot_templates():
    """프론트엔드 담당자가 아직 pots/list.html, pots/form.html을 올리기 전이라도
    백엔드 라우터·변수 전달 테스트가 동작하도록 최소 HTML을 임시 생성하고 테스트 후 정리합니다."""
    created: list[Path] = []
    pots_dir = TEMPLATES_DIR / "pots"
    pots_dir.mkdir(parents=True, exist_ok=True)

    placeholders = {
        pots_dir / "list.html": (
            "<html><body>"
            "{% for p in pots %}<div class='pot'>{{ p.title }}|{{ p.accepted_total }}|{{ p.progress_percent }}%</div>{% endfor %}"
            "{% if not pots %}<p>아직 등록된 공동구매 팟이 없어요.</p>{% endif %}"
            "</body></html>"
        ),
        pots_dir / "form.html": (
            "<html><body>"
            "<form method='post' action='/pots'>"
            "<input type='hidden' name='csrf_token' value='{{ csrf_token }}'>"
            "{% for k, v in errors.items() %}<p class='error'>{{ k }}: {{ v }}</p>{% endfor %}"
            "</form></body></html>"
        ),
        pots_dir / "detail.html": (
            "<html><body>"
            "<h1>{{ pot.title }}</h1>"
            "{% if can_join %}<a href='/pots/{{ pot.id }}/join'>내 주문 입력하고 신청하기</a>"
            "{% elif is_host %}<a href='/pots/{{ pot.id }}/requests'>신청 관리</a>"
            "{% elif my_participation %}<a href='/pots/{{ pot.id }}/joined'>내 신청 보기</a>"
            "{% else %}<span>신청할 수 없어요</span>{% endif %}"
            "</body></html>"
        ),
    }

    for path, content in placeholders.items():
        if not path.exists():
            path.write_text(content, encoding="utf-8")
            created.append(path)

    yield

    for path in created:
        if path.exists():
            path.unlink()


def _future_deadline(hours: int = 3) -> str:
    # 화면 입력처럼 한국 시간(KST) 기준 문자열
    dt = datetime.now(timezone(timedelta(hours=9))) + timedelta(hours=hours)
    return dt.strftime("%Y-%m-%dT%H:%M")


def _valid_pot_form(**overrides) -> dict:
    base = {
        "title": "엽기떡볶이 같이 시켜요",
        "description": "가온1관 로비에서 같이 받아요!",
        "category": "배달",
        "site_name": "배달의민족",
        "goal_amount": "20000",
        "delivery_fee": "3000",
        "free_delivery_min": "30000",
        "pickup_place": "가온1관 1층 로비",
        "deadline": _future_deadline(3),
        "item_name": ["엽기떡볶이 착한맛"],
        "item_qty": ["1"],
        "item_price": ["14000"],
    }
    base.update(overrides)
    return base


# ---------- 1. 팟 목록·검색·필터 ----------
def test_pot_list_empty_and_filter(client, db):
    # 비로그인 상태에서도 팟 목록 조회 가능 (빈 화면 안내 확인)
    res = client.get("/pots")
    assert res.status_code == 200
    assert "아직 열린 팟이 없어요" in res.text

    # 회원가입·로그인 후 2개의 팟 생성
    signup(client)
    login(client)

    r1 = post_form(
        client,
        "/pots",
        _valid_pot_form(title="마라탕 팟", category="배달", site_name="요기요", deadline=_future_deadline(5)),
        token_from="/pots/new",
    )
    assert r1.status_code == 303

    r2 = post_form(
        client,
        "/pots",
        _valid_pot_form(title="휴지 공동구매", category="생필품", site_name="쿠팡", deadline=_future_deadline(2)),
        token_from="/pots/new",
    )
    assert r2.status_code == 303

    # 기본 정렬(deadline): 마감 임박순(휴지 공동구매 -> 마라탕 팟)
    res_all = client.get("/pots")
    assert res_all.status_code == 200
    assert res_all.text.index("휴지 공동구매") < res_all.text.index("마라탕 팟")

    # 최신순 정렬(sort=new): 나중에 만든 마라탕 팟이 먼저
    res_new = client.get("/pots?sort=new")
    assert res_new.status_code == 200
    assert res_new.text.index("휴지 공동구매") < res_new.text.index("마라탕 팟")

    # 카테고리 필터
    res_cat = client.get("/pots?category=생필품")
    assert "휴지 공동구매" in res_cat.text
    assert "마라탕 팟" not in res_cat.text

    # 검색어 필터 (구매 사이트명 검색)
    res_q = client.get("/pots?q=요기요")
    assert "마라탕 팟" in res_q.text
    assert "휴지 공동구매" not in res_q.text


# ---------- 2. 팟 만들기 인증 & 정상 생성 ----------
def test_new_pot_requires_login(client):
    res = client.get("/pots/new", follow_redirects=False)
    assert res.status_code == 303
    assert "/login" in res.headers["location"]


def test_create_pot_success_and_db_state(client, db):
    signup(client)
    login(client)

    get_res = client.get("/pots/new")
    assert get_res.status_code == 200

    res = post_form(
        client,
        "/pots",
        _valid_pot_form(
            item_name=["엽기떡볶이", "주먹밥"],
            item_qty=["1", "2"],
            item_price=["14000", "2000"],
        ),
        token_from="/pots/new",
    )
    assert res.status_code == 303
    assert res.headers["location"].startswith("/pots/")

    pot = db.scalar(select(Pot))
    assert pot is not None
    assert pot.status == PotStatus.RECRUITING.value
    assert pot.goal_amount == 20000

    # 총대 본인 Participation(ACCEPTED, held_amount=0) 및 OrderItem 2건 생성 검증
    part = db.scalar(select(Participation).where(Participation.pot_id == pot.id))
    assert part is not None
    assert part.status == ParticipationStatus.ACCEPTED.value
    assert part.held_amount == 0
    assert part.item_total == 18000  # 14000*1 + 2000*2

    items = list(db.scalars(select(OrderItem).where(OrderItem.participation_id == part.id)).all())
    assert len(items) == 2

    # 모델 계산 프로퍼티 검증
    assert pot.accepted_total == 18000
    assert pot.remaining_amount == 2000
    assert pot.progress_percent == 90
    assert pot.applicant_count == 1
    assert pot.free_delivery_remaining == 12000

    # 총대 잔액은 차감되지 않고 가입 보너스(100,000P) 그대로 유지
    user = db.scalar(select(User))
    assert user.balance == 100_000


# ---------- 3. 팟 만들기 입력 검증 오류 (400) ----------
def test_create_pot_validation_errors(client, db):
    signup(client)
    login(client)

    # 1) 과거 마감 시각 -> 400
    past_dt = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    res_past = post_form(client, "/pots", _valid_pot_form(deadline=past_dt), token_from="/pots/new")
    assert res_past.status_code == 400
    assert "deadline" in res_past.text

    # 2) 무료배달 기준 금액 < 목표 금액 -> 400
    res_fee = post_form(
        client,
        "/pots",
        _valid_pot_form(goal_amount="20000", free_delivery_min="15000"),
        token_from="/pots/new",
    )
    assert res_fee.status_code == 400
    assert "free_delivery_min" in res_fee.text

    # 3) 총대 본인의 주문 항목 누락 -> 400
    res_no_item = post_form(
        client,
        "/pots",
        _valid_pot_form(item_name=[], item_qty=[], item_price=[]),
        token_from="/pots/new",
    )
    assert res_no_item.status_code == 400
    assert "items" in res_no_item.text

    # 오류가 난 경우 DB에 팟이 저장되지 않았는지 확인
    assert db.scalar(select(Pot)) is None

# ---------- 4. 팟 상세 조회 (404 및 역할별 분기) ----------
def test_pot_detail_not_found_404(client):
    res = client.get("/pots/99999")
    assert res.status_code == 404


def test_pot_detail_role_branches(client, db):
    # 1) 총대 회원가입·로그인 후 팟 생성
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(title="치킨 같이 시켜요"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    # 총대 본인 조회 -> '신청 관리' 및 '팟 정보 수정' 버튼 노출
    res_host = client.get(f"/pots/{pot.id}")
    assert res_host.status_code == 200
    assert "치킨 같이 시켜요" in res_host.text
    assert "신청 관리" in res_host.text
    assert "팟 정보 수정" in res_host.text

    # 2) 다른 회원(비참여자) 로그인 후 조회 -> '내 주문 입력하고 신청하기' 노출
    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
    res_guest = client.get(f"/pots/{pot.id}")
    assert res_guest.status_code == 200
    assert "내 주문 입력하고 신청하기" in res_guest.text

    # 3) 해당 회원의 참여 신청(PENDING)이 DB에 있을 때 조회 -> '내 신청 보기' 노출
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    db.add(
        Participation(
            pot_id=pot.id,
            user_id=member.id,
            item_total=10000,
            held_amount=13000,
            status=ParticipationStatus.PENDING.value,
        )
    )
    db.commit()

    res_participant = client.get(f"/pots/{pot.id}")
    assert res_participant.status_code == 200
    assert "내 신청 보기" in res_participant.text


# ---------- 5. 팟 정보 수정 (403 권한 제한 & 신청자 존재 시 금액 수정 제한) ----------
def test_edit_pot_forbidden_for_non_host(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    # 총대가 아닌 다른 회원으로 로그인
    signup(client, school_email="other123@duksung.ac.kr", nickname="타인덕새")
    login(client, email="other123@duksung.ac.kr")

    # 수정 화면 접근(GET) -> 403
    res_get = client.get(f"/pots/{pot.id}/edit")
    assert res_get.status_code == 403

    # 수정 제출(POST) -> 403
    res_post = post_form(
        client,
        f"/pots/{pot.id}/edit",
        {
            "title": "해킹 시도 제목",
            "description": "설명",
            "category": "배달",
            "site_name": "배민",
            "goal_amount": "10000",
            "delivery_fee": "0",
            "free_delivery_min": "",
            "pickup_place": "정문",
            "deadline": _future_deadline(4),
        },
        token_from="/pots/new",
    )
    assert res_post.status_code == 403


def test_edit_pot_success_and_amount_locked_when_applicant_exists(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(
            title="원래 제목",
            goal_amount="20000",
            delivery_fee="3000",
            free_delivery_min="30000",
            pickup_place="가온1관 로비",
        ),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    # 1) 신청자가 없을 때는 금액 필드까지 모두 정상 수정 가능
    res_unlocked = post_form(
        client,
        f"/pots/{pot.id}/edit",
        {
            "title": "1차 수정 제목",
            "description": "수정된 안내 문구",
            "category": "배달",
            "site_name": "배달의민족",
            "goal_amount": "25000",
            "delivery_fee": "4000",
            "free_delivery_min": "35000",
            "pickup_place": "가온2관 로비",
            "deadline": _future_deadline(5),
        },
        token_from=f"/pots/{pot.id}/edit",
    )
    assert res_unlocked.status_code == 303
    db.refresh(pot)
    assert pot.title == "1차 수정 제목"
    assert pot.goal_amount == 25000
    assert pot.delivery_fee == 4000
    assert pot.free_delivery_min == 35000
    assert pot.pickup_place == "가온2관 로비"

    # 2) 참여 신청이 1건 추가된 이후에는 금액 잠금(amount_locked=True) 적용
    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    db.add(
        Participation(
            pot_id=pot.id,
            user_id=member.id,
            item_total=12000,
            held_amount=16000,
            status=ParticipationStatus.PENDING.value,
        )
    )
    db.commit()

    # 수정 화면에 금액 잠금 안내 문구 노출 확인
    edit_page = client.get(f"/pots/{pot.id}/edit")
    assert edit_page.status_code == 200
    assert "목표 금액, 배송비, 무료배달 기준은 바꿀 수 없어요" in edit_page.text

    # POST로 금액 변경을 함께 요청해도 제목·수령 장소·설명만 바뀌고 금액은 기존 값 유지
    res_locked = post_form(
        client,
        f"/pots/{pot.id}/edit",
        {
            "title": "2차 수정 제목",
            "description": "다시 수정된 안내 문구",
            "category": "배달",
            "site_name": "배달의민족",
            "goal_amount": "99000",
            "delivery_fee": "0",
            "free_delivery_min": "99000",
            "pickup_place": "국제기숙사 로비",
            "deadline": _future_deadline(6),
        },
        token_from=f"/pots/{pot.id}/edit",
    )
    assert res_locked.status_code == 303
    db.refresh(pot)
    assert pot.title == "2차 수정 제목"
    assert pot.description == "다시 수정된 안내 문구"
    assert pot.pickup_place == "국제기숙사 로비"
    assert pot.goal_amount == 25000
    assert pot.delivery_fee == 4000
    assert pot.free_delivery_min == 35000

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

# ---------- 10. 도착 알리기 (POST /pots/{pot_id}/arrive) ----------
def test_arrive_pot_requires_login_404_and_non_host_403(client, db):
    # 1) 비로그인 요청 시 차단 확인 (CSRF 선검증 시 403, 인증 리다이렉트 시 303)
    res_unauth = client.post("/pots/1/arrive", data={})
    assert res_unauth.status_code in (303, 403)
    if res_unauth.status_code == 303:
        assert "/login" in res_unauth.headers["location"]

    # 총대 팟 생성
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="도착 테스트 팟", goal_amount="20000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))
    pot.status = PotStatus.ORDERED.value
    db.commit()

    # 2) 존재하지 않는 팟 요청 시 404
    res_404 = post_form(client, "/pots/99999/arrive", {}, token_from="/pots/new")
    assert res_404.status_code == 404

    # 3) 총대가 아닌 다른 회원 요청 시 403 및 상태·arrived_at 미변경 확인
    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
    res_403 = post_form(client, f"/pots/{pot.id}/arrive", {}, token_from="/pots/new")
    assert res_403.status_code == 403

    db.refresh(pot)
    assert pot.status == PotStatus.ORDERED.value
    assert pot.arrived_at is None


def test_arrive_pot_blocks_non_ordered_status_400(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="모집중 도착 차단 팟", goal_amount="20000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))
    assert pot.status == PotStatus.RECRUITING.value

    # ORDERED 상태가 아닐 때 요청하면 400 거부
    res = post_form(client, f"/pots/{pot.id}/arrive", {}, token_from="/pots/new")
    assert res.status_code == 400

    db.refresh(pot)
    assert pot.status == PotStatus.RECRUITING.value
    assert pot.arrived_at is None


def test_arrive_pot_success_updates_status_and_arrived_at(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(title="도착 완료 테스트 팟", goal_amount="20000", delivery_fee="3000"),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))
    pot.status = PotStatus.ORDERED.value
    pot.arrived_at = None
    db.commit()

    res = post_form(client, f"/pots/{pot.id}/arrive", {}, token_from="/pots/new")
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/requests"

    db.refresh(pot)
    assert pot.status == PotStatus.ARRIVED.value
    assert pot.arrived_at is not None

# ---------- 11. 주문 완료 처리 (POST /pots/{pot_id}/order) ----------
def test_order_pot_requires_login_404_and_non_host_403(client, db):
    # 1) 비로그인 요청 시 차단 확인 (CSRF 선검증 시 403, 인증 리다이렉트 시 303)
    res_unauth = client.post("/pots/1/order", data={})
    assert res_unauth.status_code in (303, 403)
    if res_unauth.status_code == 303:
        assert "/login" in res_unauth.headers["location"]

    # 총대 팟 생성 (목표 금액 20,000원, 총대 주문 20,000원으로 달성 상태)
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(
        client,
        "/pots",
        _valid_pot_form(
            title="주문 완료 권한 테스트 팟",
            goal_amount="20000",
            delivery_fee="3000",
            item_name=["엽기떡볶이"],
            item_qty=["1"],
            item_price=["20000"],
        ),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    # 2) 존재하지 않는 팟 요청 시 404
    res_404 = post_form(client, "/pots/99999/order", {}, token_from="/pots/new")
    assert res_404.status_code == 404

    # 3) 총대가 아닌 다른 회원 요청 시 403 및 상태·ordered_at 미변경 확인
    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
    res_403 = post_form(client, f"/pots/{pot.id}/order", {}, token_from="/pots/new")
    assert res_403.status_code == 403

    db.refresh(pot)
    assert pot.status == PotStatus.RECRUITING.value
    assert pot.ordered_at is None


def test_order_pot_blocks_unmet_goal_or_non_recruiting_400(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    # 총대 주문 14,000원 < 목표 금액 20,000원 (목표 금액 미달)
    post_form(
        client,
        "/pots",
        _valid_pot_form(
            title="목표 미달 주문 차단 팟",
            goal_amount="20000",
            delivery_fee="3000",
            item_name=["엽기떡볶이"],
            item_qty=["1"],
            item_price=["14000"],
        ),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))
    assert pot.status == PotStatus.RECRUITING.value
    assert pot.accepted_total == 14000

    # 1) 목표 금액 미달 상태에서 주문 완료 요청 시 400 거부
    res_unmet = post_form(client, f"/pots/{pot.id}/order", {}, token_from="/pots/new")
    assert res_unmet.status_code == 400

    db.refresh(pot)
    assert pot.status == PotStatus.RECRUITING.value
    assert pot.ordered_at is None

    # 2) 이미 ORDERED 등 RECRUITING이 아닌 상태에서 재요청 시 400 거부
    pot.status = PotStatus.ORDERED.value
    db.commit()

    res_wrong_status = post_form(client, f"/pots/{pot.id}/order", {}, token_from="/pots/new")
    assert res_wrong_status.status_code == 400


def test_order_pot_success_updates_status_and_ordered_at(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    # 총대 주문 14,000원 + 참여자 확정 10,000원 = 24,000원 >= 목표 금액 20,000원
    post_form(
        client,
        "/pots",
        _valid_pot_form(
            title="주문 완료 성공 팟",
            goal_amount="20000",
            delivery_fee="3000",
            item_name=["엽기떡볶이"],
            item_qty=["1"],
            item_price=["14000"],
        ),
        token_from="/pots/new",
    )
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    db.add(
        Participation(
            pot_id=pot.id,
            user_id=member.id,
            item_total=10000,
            held_amount=13000,
            status=ParticipationStatus.ACCEPTED.value,
        )
    )
    db.commit()

    res = post_form(client, f"/pots/{pot.id}/order", {}, token_from=f"/pots/{pot.id}/requests")
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/requests"

    db.refresh(pot)
    assert pot.status == PotStatus.ORDERED.value
    assert pot.ordered_at is not None

# ---------- 12. 댓글 작성 및 상세 조회 반영 (POST /pots/{pot_id}/comments) ----------
def test_create_comment_requires_login_and_404_for_missing_pot(client, db):
    # 1) 비로그ddocker compose up -d --build인 요청 시 차단 확인 (CSRF 선검증 시 403, 인증 리다이렉트 시 303)
    res_unauth = client.post("/pots/1/comments", data={"content": "안녕하세요"})
    assert res_unauth.status_code in (303, 403)
    if res_unauth.status_code == 303:
        assert "/login" in res_unauth.headers["location"]

    # 2) 존재하지 않는 팟 요청 시 404
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")

    res_404 = post_form(
        client,
        "/pots/99999/comments",
        {"content": "없는 팟 댓글"},
        token_from="/pots/new",
    )
    assert res_404.status_code == 404


def test_create_comment_rejects_empty_or_overlong_content_400(client, db):
    from app.models import Comment

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(title="댓글 검증 팟"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    # 1) 빈 값 / 공백만 있는 입력 -> 400
    res_empty = post_form(
        client,
        f"/pots/{pot.id}/comments",
        {"content": "   "},
        token_from="/pots/new",
    )
    assert res_empty.status_code == 400

    # 2) 300자 초과 입력 -> 400
    res_too_long = post_form(
        client,
        f"/pots/{pot.id}/comments",
        {"content": "가" * 301},
        token_from="/pots/new",
    )
    assert res_too_long.status_code == 400

    assert list(db.scalars(select(Comment).where(Comment.pot_id == pot.id)).all()) == []


def test_create_comment_success_and_shown_on_detail(client, db):
    from app.models import Comment

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(title="댓글 정상 팟"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")

    res = post_form(
        client,
        f"/pots/{pot.id}/comments",
        {"content": "  수령 시간 6시 반 괜찮나요?  "},
        token_from="/pots/new",
    )
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}"

    comments = list(db.scalars(select(Comment).where(Comment.pot_id == pot.id)).all())
    assert len(comments) == 1
    assert comments[0].content == "수령 시간 6시 반 괜찮나요?"

    detail_res = client.get(f"/pots/{pot.id}")
    assert detail_res.status_code == 200
    assert "수령 시간 6시 반 괜찮나요?" in detail_res.text


def test_migrate_legacy_recruited_at_not_null_allows_pot_creation(client, db):
    from app.database import engine, migrate_sqlite_schema

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")

    # 기존 팟 + 참여자 데이터 1건 생성 (외래키 참조 유지 확인용)
    res_old = post_form(
        client,
        "/pots",
        _valid_pot_form(
            title="기존 팟",
            goal_amount="10000",
            item_name=["김밥"],
            item_qty=["1"],
            item_price=["10000"],
        ),
        token_from="/pots/new",
    )
    assert res_old.status_code == 303

    # 옛 스키마 상태(pots.recruited_at NOT NULL)로 되돌린 뒤 마이그레이션 실행
    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        raw.commit()
        cur.execute("PRAGMA foreign_keys=OFF")
        cur.execute("BEGIN")
        cur.execute(
            """
            CREATE TABLE pots__legacy (
                id INTEGER NOT NULL,
                host_id INTEGER NOT NULL,
                title VARCHAR(100) NOT NULL,
                description VARCHAR(200) NOT NULL,
                category VARCHAR(20) NOT NULL,
                site_name VARCHAR(50) NOT NULL,
                goal_amount INTEGER NOT NULL,
                delivery_fee INTEGER NOT NULL,
                free_delivery_min INTEGER,
                pickup_place VARCHAR(100) NOT NULL,
                deadline DATETIME NOT NULL,
                status VARCHAR(20) NOT NULL,
                recruited_at DATETIME NOT NULL,
                ordered_at DATETIME,
                arrived_at DATETIME,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                PRIMARY KEY (id),
                FOREIGN KEY(host_id) REFERENCES users (id)
            )
            """
        )
        cur.execute("INSERT INTO pots__legacy SELECT * FROM pots")
        cur.execute("DROP TABLE pots")
        cur.execute("ALTER TABLE pots__legacy RENAME TO pots")
        raw.commit()
    finally:
        raw.cursor().execute("PRAGMA foreign_keys=ON")
        raw.close()

    migrate_sqlite_schema()

    # 목표 금액 미달 상태에서 새 팟 생성 시 recruited_at=None 이어도 500 없이 성공해야 함
    res_new = post_form(
        client,
        "/pots",
        _valid_pot_form(
            title="새 팟",
            goal_amount="20000",
            item_name=["떡볶이"],
            item_qty=["1"],
            item_price=["14000"],
        ),
        token_from="/pots/new",
    )
    assert res_new.status_code == 303

    pots = list(db.scalars(select(Pot).order_by(Pot.id.asc())).all())
    assert len(pots) == 2
    assert pots[0].title == "기존 팟"
    assert pots[1].title == "새 팟"
    assert pots[1].recruited_at is None


# ---------- 모집 중이 아닌 팟 수정 차단 (#65) ----------
@pytest.mark.parametrize(
    "status",
    [
        PotStatus.ORDERED.value,
        PotStatus.ARRIVED.value,
        PotStatus.ON_HOLD.value,
        PotStatus.SETTLED.value,
        PotStatus.CANCELED.value,
    ],
)
def test_edit_blocked_unless_recruiting(client, db, status):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(title="원래 제목"), token_from="/pots/new")
    pot = db.scalar(select(Pot))
    pot.status = status
    db.commit()

    assert client.get(f"/pots/{pot.id}/edit").status_code == 400
    assert "팟 정보 수정" not in client.get(f"/pots/{pot.id}").text  # 상세의 수정 버튼도 숨김

    res = post_form(
        client,
        f"/pots/{pot.id}/edit",
        _valid_pot_form(title="바꾼 제목", delivery_fee="99000", goal_amount="1000"),
        token_from="/pots/new",
    )
    assert res.status_code == 400

    db.expire_all()
    pot = db.get(Pot, pot.id)
    assert (pot.title, pot.delivery_fee, pot.goal_amount, pot.status) == ("원래 제목", 3000, 20000, status)


def test_edit_service_blocks_non_recruiting(client, db):
    from app.schemas.pots import PotUpdateForm
    from app.services import pots as pot_service

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(), token_from="/pots/new")
    pot = db.scalar(select(Pot))
    host = db.get(User, pot.host_id)
    pot.status = PotStatus.SETTLED.value
    db.commit()
    base = _valid_pot_form()
    form = PotUpdateForm(
        title="바꾼 제목", description=base["description"], category=base["category"],
        site_name=base["site_name"], goal_amount=1000, delivery_fee=0, free_delivery_min=None,
        pickup_place=base["pickup_place"], deadline=base["deadline"],
    )
    with pytest.raises(pot_service.InvalidPotState):
        pot_service.update_pot(db, pot, host, form)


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
