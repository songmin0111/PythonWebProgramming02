"""#83 모집 중 신청 관리 화면에서 신청 상세 확인 화면으로 가는 링크 테스트"""
import re

from sqlalchemy import select

from app.models import ParticipationStatus, User
from tests.conftest import login, signup
from tests.pot_helpers import ensure_pot_templates  # noqa: F401 (autouse fixture)
from tests.test_concurrency import _member, _pot, _user

HOST = "host1234@duksung.ac.kr"


def test_pending_card_links_to_request_detail(client, db):
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    host = db.scalar(select(User).where(User.school_email == HOST))
    pot = _pot(db, host)
    part = _member(db, pot, _user(db, "member01@duksung.ac.kr"), ParticipationStatus.PENDING.value)
    db.commit()

    res = client.get(f"/pots/{pot.id}/requests")

    assert res.status_code == 200
    href = f'href="/pots/{pot.id}/requests/{part.id}"'
    card = re.search(rf"<a[^>]*{href}[^>]*>(?:(?!</a>).)*확인하기", res.text, re.S)
    assert card
