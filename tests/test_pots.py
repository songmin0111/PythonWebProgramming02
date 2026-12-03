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
    dt = datetime.now(timezone.utc) + timedelta(hours=hours)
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