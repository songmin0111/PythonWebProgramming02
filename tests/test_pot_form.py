"""팟 만들기·입력 검증·정보 수정 테스트"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import OrderItem, Participation, ParticipationStatus, Pot, PotStatus, User
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _future_deadline, _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)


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
