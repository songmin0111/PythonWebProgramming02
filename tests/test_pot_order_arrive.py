"""주문 완료 처리·도착 알리기 테스트"""
from sqlalchemy import select

from app.models import LedgerEntry, Participation, ParticipationStatus, Pot, PotStatus, User
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)
from tests.test_concurrency import _member, _user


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
    _member(db, pot, _user(db, "member01@duksung.ac.kr"), ParticipationStatus.ACCEPTED.value)

    res = post_form(client, f"/pots/{pot.id}/arrive", {}, token_from="/pots/new")
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/requests"

    db.refresh(pot)
    assert pot.status == PotStatus.ARRIVED.value
    assert pot.arrived_at is not None


def test_arrive_host_only_pot_settles_immediately(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(goal_amount="10000"), token_from="/pots/new")
    pot = db.scalar(select(Pot))
    post_form(client, f"/pots/{pot.id}/order", {}, token_from="/pots/new")

    res = post_form(client, f"/pots/{pot.id}/arrive", {}, token_from="/pots/new")

    assert res.status_code == 303
    db.refresh(pot)
    assert pot.status == PotStatus.SETTLED.value
    host_part = db.scalar(select(Participation).where(Participation.pot_id == pot.id))
    db.refresh(host_part)
    assert host_part.status == ParticipationStatus.SETTLED.value
    assert db.scalar(select(LedgerEntry).where(LedgerEntry.pot_id == pot.id)) is None  # 총대 몫은 직접 결제라 포인트 이동 없음
    page = client.get(f"/pots/{pot.id}/requests")  # 정산 완료 화면으로 이동
    assert "0P 정산 완료" in page.text
    assert "참여자 없이 진행한 팟이에요" in page.text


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
