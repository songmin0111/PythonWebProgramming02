"""#84 팟 수정 화면에서 총대 메뉴 수정 테스트"""
from sqlalchemy import select

from app.models import ParticipationStatus, Pot, PotStatus
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)
from tests.test_concurrency import _member, _user

HOST = "host1234@duksung.ac.kr"


def _my_pot(client, db):
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    post_form(client, "/pots", _valid_pot_form(), token_from="/pots/new")
    return db.scalar(select(Pot))


def _edit(client, pot, names, prices, qtys=None):
    form = _valid_pot_form(item_name=names, item_price=prices, item_qty=qtys or ["1"] * len(names))
    return post_form(client, f"/pots/{pot.id}/edit", form,
                     token_from=f"/pots/{pot.id}/edit")


def _host_items(db, pot):
    db.expire_all()
    part = next(p for p in pot.participations if p.user_id == pot.host_id)
    return part.item_total, [(i.name, i.qty, i.price) for i in part.items]


def test_edit_page_prefills_host_menu(client, db):
    pot = _my_pot(client, db)

    res = client.get(f"/pots/{pot.id}/edit")

    assert res.status_code == 200
    assert 'value="엽기떡볶이 착한맛"' in res.text
    assert 'value="14000"' in res.text


def test_host_can_change_menu_with_applicants(client, db):
    pot = _my_pot(client, db)
    _member(db, pot, _user(db, "member01@duksung.ac.kr"), ParticipationStatus.PENDING.value)

    res = _edit(client, pot, ["마라탕", "꿔바로우"], ["9000", "12000"], ["2", "1"])

    assert res.status_code == 303
    assert _host_items(db, pot) == (30000, [("마라탕", 2, 9000), ("꿔바로우", 1, 12000)])
    assert pot.accepted_total == 30000
    assert pot.recruited_at is not None  # 목표 20,000원을 처음 채움


def test_cleared_row_removes_that_menu(client, db):
    pot = _my_pot(client, db)

    res = _edit(client, pot, ["", "마라탕"], ["", "9000"])

    assert res.status_code == 303
    assert _host_items(db, pot) == (9000, [("마라탕", 1, 9000)])


def test_clearing_every_menu_is_rejected(client, db):
    pot = _my_pot(client, db)

    res = _edit(client, pot, [""], [""])

    assert res.status_code == 400
    assert "1개 이상" in res.text
    assert _host_items(db, pot)[0] == 14000


def test_menu_cannot_change_after_recruiting(client, db):
    pot = _my_pot(client, db)
    token_page = f"/pots/{pot.id}/edit"
    pot.status = PotStatus.ORDERED.value
    db.commit()

    res = post_form(client, token_page, _valid_pot_form(item_name=["마라탕"], item_price=["9000"]),
                    token_from="/pots/new")

    assert res.status_code == 400
    assert _host_items(db, pot)[0] == 14000


def test_non_host_cannot_change_menu(client, db):
    pot = _my_pot(client, db)
    signup(client, school_email="other123@duksung.ac.kr", nickname="남의덕새")
    login(client, email="other123@duksung.ac.kr")

    res = post_form(client, f"/pots/{pot.id}/edit", _valid_pot_form(item_name=["마라탕"], item_price=["9000"]),
                    token_from="/pots/new")

    assert res.status_code == 403
    assert _host_items(db, pot)[0] == 14000
