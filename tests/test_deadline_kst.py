"""마감 시각 입력(KST)이 UTC로 저장되고 화면에는 다시 KST로 보이는지 테스트"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import Pot
from app.templating import datetime_local, deadline_clock
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)

KST = timezone(timedelta(hours=9))


def test_deadline_input_is_kst_and_shown_as_kst(client, db):
    signup(client)
    login(client)
    tomorrow = (datetime.now(KST) + timedelta(days=1)).date()
    typed = f"{tomorrow:%Y-%m-%d}T20:00"
    res = post_form(client, "/pots", _valid_pot_form(deadline=typed), token_from="/pots/new")
    assert res.status_code == 303

    pot = db.scalar(select(Pot))
    stored = pot.deadline if pot.deadline.tzinfo else pot.deadline.replace(tzinfo=timezone.utc)
    assert stored.astimezone(timezone.utc).hour == 11  # 20:00 KST = 11:00 UTC

    assert deadline_clock(pot.deadline).endswith("20:00")
    assert datetime_local(pot.deadline) == typed
