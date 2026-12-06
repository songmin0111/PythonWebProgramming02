"""신청 불가일 때 join.html에 안내 문구가 보이는지 테스트"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import Pot
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)


def test_join_shows_notice_when_deadline_passed(client, db):
    # 목표 금액을 채운 팟이라 마감이 지나도 자동 취소되지 않고, 신청만 막힘
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(title="마감된 팟", goal_amount="14000"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
    token_page = f"/pots/{pot.id}/join"
    client.get(token_page)  # 마감 전에 신청 화면을 열어 둔 상황

    pot.deadline = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()

    res = post_form(
        client, f"/pots/{pot.id}/join",
        {"item_name": ["마라탕"], "item_qty": ["1"], "item_price": ["10000"]},
        token_from="/pots/new",
    )
    assert res.status_code == 400
    assert "신청할 수 없어요" in res.text
    assert "모집 마감 시각이 지났어요" in res.text
