"""수령 확인(24) · 수령 확인 완료(25) · 정산 완료(20) 화면 테스트"""
from datetime import datetime, timezone

from sqlalchemy import select

from app.models import OrderItem, Participation, ParticipationStatus, Pot, PotStatus, User
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)

HOST = "host1234@duksung.ac.kr"
MEMBER = "member12@duksung.ac.kr"


def _arrived_pot(client, db):
    """총대(주문 14,000원) + 참여자(주문 10,000원, 13,000P 보관)가 확정된 ARRIVED 팟"""
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    post_form(client, "/pots", _valid_pot_form(title="정산 화면 팟"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    signup(client, school_email=MEMBER, nickname="참여덕새")
    member = db.scalar(select(User).where(User.school_email == MEMBER))
    member.balance -= 13000
    part = Participation(
        pot_id=pot.id, user_id=member.id, item_total=10000, held_amount=13000,
        status=ParticipationStatus.ACCEPTED.value,
    )
    db.add(part)
    db.flush()
    db.add(OrderItem(participation_id=part.id, name="마라탕", qty=1, price=10000))
    now = datetime.now(timezone.utc)
    pot.status = PotStatus.ARRIVED.value
    pot.ordered_at = now
    pot.arrived_at = now
    db.commit()
    return pot, part, member


def test_progress_page_arrived_shows_confirm_button(client, db):
    pot, part, _ = _arrived_pot(client, db)
    login(client, email=MEMBER)

    res = client.get(f"/pots/{pot.id}/progress")
    assert res.status_code == 200
    assert "음식이 도착했어요" in res.text
    assert "13,000P 보관 중" in res.text
    assert "참여덕새 (나)" in res.text
    assert f'action="/pots/{pot.id}/confirm"' in res.text
    assert "문제가 있어요 (정산 보류)" in res.text


def test_progress_page_404_without_joined_participation(client, db):
    pot, _, _ = _arrived_pot(client, db)
    signup(client, school_email="other123@duksung.ac.kr", nickname="구경덕새")
    login(client, email="other123@duksung.ac.kr")
    assert client.get(f"/pots/{pot.id}/progress").status_code == 404


def test_confirmed_page_waiting_and_settled(client, db):
    pot, part, member = _arrived_pot(client, db)
    login(client, email=MEMBER)

    # 수령 확인 전이면 수령 확인 화면으로 보냄
    res = client.get(f"/pots/{pot.id}/confirmed", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/progress"

    # 확인했지만 아직 전원 확인 전
    part.status = ParticipationStatus.CONFIRMED.value
    db.commit()
    res = client.get(f"/pots/{pot.id}/confirmed")
    assert res.status_code == 200
    assert "수령 확인했어요" in res.text
    assert "돌려받을 보관 포인트" in res.text

    # 정산까지 끝남: 배송비 3,000원 ÷ 2명 = 1,500P, 환불 13,000 - 10,000 - 1,500 = 1,500P
    part.status = ParticipationStatus.SETTLED.value
    part.fee_share = 1500
    pot.status = PotStatus.SETTLED.value
    db.commit()
    res = client.get(f"/pots/{pot.id}/confirmed")
    assert "총대덕새님에게 정산됐어요" in res.text
    assert "돌려받은 보관 포인트" in res.text
    assert "1,500P" in res.text
    assert "+" not in res.text.split("summary-box", 1)[1].split("</section>", 1)[0]


def test_settled_page_for_host(client, db):
    pot, part, _ = _arrived_pot(client, db)

    # 정산 전에는 신청 관리 화면으로 보냄
    login(client, email=HOST)
    res = client.get(f"/pots/{pot.id}/settled", follow_redirects=False)
    assert res.status_code == 303

    # 참여자가 수령 확인 → 전원 확인이라 자동 정산
    login(client, email=MEMBER)
    post_form(client, f"/pots/{pot.id}/confirm", {}, token_from=f"/pots/{pot.id}/progress")

    login(client, email=HOST)
    # 정산 후 신청 관리 화면은 정산 완료 화면으로 보냄
    res = client.get(f"/pots/{pot.id}/requests", follow_redirects=False)
    assert res.headers["location"] == f"/pots/{pot.id}/settled"

    res = client.get(f"/pots/{pot.id}/settled")
    assert res.status_code == 200
    assert "11,500P 정산 완료" in res.text
    assert "참여자 1명 모두 확인" in res.text
    assert "참여자 주문 10,000P + 배송비 분담 1,500P" in res.text
    assert "100,000P" in res.text  # 정산 전 사용 가능
    assert "111,500P" in res.text  # 정산 후 사용 가능

    # 참여자는 볼 수 없음
    login(client, email=MEMBER)
    assert client.get(f"/pots/{pot.id}/settled").status_code == 403
