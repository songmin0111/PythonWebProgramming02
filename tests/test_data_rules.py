"""#52 데이터 규칙 빈틈 · Docker 사진 업로드 테스트"""
from dataclasses import replace

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.models import LedgerEntry, LedgerType, Participation, ParticipationStatus, Pot, PotStatus, User
from app.routers import pots as pots_router
from app.services import pots as pot_service
from tests.conftest import login, post_form, signup
from tests.test_pots import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)

HOST = "host1234@duksung.ac.kr"
MEMBER = "member12@duksung.ac.kr"
PNG = bytes.fromhex("89504e470d0a1a0a") + b"\x00" * 32  # PNG 매직 넘버로 시작하는 작은 파일


@pytest.fixture(autouse=True)
def tmp_upload_dir(tmp_path, monkeypatch):
    """사진은 테스트용 임시 폴더에 저장"""
    fake = replace(get_settings(), upload_dir=str(tmp_path))
    monkeypatch.setattr(pots_router, "get_settings", lambda: fake)
    return tmp_path


def _host_pot(client, db, **overrides):
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    post_form(client, "/pots", _valid_pot_form(**overrides), token_from="/pots/new")
    return db.scalar(select(Pot))


def _member(client, db):
    signup(client, school_email=MEMBER, nickname="참여덕새")
    login(client, email=MEMBER)
    return db.scalar(select(User).where(User.school_email == MEMBER))


# ---------- recruited_at ----------
def test_recruited_at_empty_until_goal_met(client, db):
    pot = _host_pot(client, db)  # 총대 14,000원 < 목표 20,000원
    assert pot.recruited_at is None


def test_recruited_at_set_when_host_alone_meets_goal(client, db):
    pot = _host_pot(client, db, goal_amount="10000", free_delivery_min="")
    assert pot.recruited_at is not None


# ---------- 수락은 모집 중일 때만 ----------
def test_accept_only_while_recruiting(client, db):
    pot = _host_pot(client, db)
    member = _member(client, db)
    part = Participation(pot_id=pot.id, user_id=member.id, item_total=10000, held_amount=13000,
                         status=ParticipationStatus.PENDING.value)
    db.add(part)
    pot.status = PotStatus.ORDERED.value
    db.commit()

    login(client, email=HOST)
    res = post_form(client, f"/pots/{pot.id}/requests/{part.id}/accept", {}, token_from="/pots/new")
    assert res.status_code == 400
    db.refresh(part)
    assert part.status == ParticipationStatus.PENDING.value


# ---------- 거절·취소된 신청은 금액 잠금에서 제외 ----------
@pytest.mark.parametrize("status,locked", [
    (ParticipationStatus.PENDING.value, True),
    (ParticipationStatus.ACCEPTED.value, True),
    (ParticipationStatus.REJECTED.value, False),
    (ParticipationStatus.CANCELED.value, False),
    (ParticipationStatus.REFUNDED.value, False),
])
def test_amount_lock_ignores_finished_applications(client, db, status, locked):
    pot = _host_pot(client, db)
    member = _member(client, db)
    db.add(Participation(pot_id=pot.id, user_id=member.id, item_total=10000, held_amount=13000, status=status))
    db.commit()
    db.refresh(pot)
    assert pot_service.has_other_applicants(pot) is locked


# ---------- 원장 pot_id 외래키 ----------
def test_ledger_pot_id_must_exist(client, db):
    _host_pot(client, db)
    host = db.scalar(select(User).where(User.school_email == HOST))
    db.add(LedgerEntry(user_id=host.id, type=LedgerType.REFUND.value, pot_id=99999, amount=1000, balance_after=1))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


# ---------- 금액 칸 최소·최대값 ----------
@pytest.mark.parametrize("field,value", [
    ("goal_amount", "0"),
    ("goal_amount", "-1000"),
    ("goal_amount", "99999999999999999999"),
    ("delivery_fee", "-1"),
    ("delivery_fee", "99999999999999999999"),
    ("item_price", ["0"]),
    ("item_price", ["99999999999999999999"]),
    ("item_qty", ["100"]),
])
def test_pot_amounts_out_of_range_are_400(client, db, field, value):
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    res = post_form(client, "/pots", _valid_pot_form(**{field: value}), token_from="/pots/new")
    assert res.status_code == 400
    assert db.scalar(select(Pot)) is None


@pytest.mark.parametrize("price", ["0", "-500", "99999999999999999999"])
def test_join_price_out_of_range_is_400(client, db, price):
    pot = _host_pot(client, db)
    _member(client, db)
    res = post_form(client, f"/pots/{pot.id}/join",
                    {"item_name": ["마라탕"], "item_qty": ["1"], "item_price": [price]})
    assert res.status_code == 400
    assert db.scalar(select(Participation).where(Participation.pot_id == pot.id,
                                                 Participation.held_amount > 0)) is None


# ---------- 사진 업로드 · 보여 주기 ----------
def _join_with_photo(client, pot, content, name="menu.png"):
    return post_form(client, f"/pots/{pot.id}/join",
                     {"item_name": ["마라탕"], "item_qty": ["1"], "item_price": ["10000"]},
                     files={"photo": (name, content, "image/png")})


def test_join_with_photo_saves_and_serves(client, db, tmp_upload_dir):
    pot = _host_pot(client, db)
    _member(client, db)
    res = _join_with_photo(client, pot, PNG)
    assert res.status_code == 303

    part = db.scalar(select(Participation).where(Participation.image_path.is_not(None)))
    assert part.image_path.startswith("/uploads/participations/")
    saved = list((tmp_upload_dir / "participations").iterdir())
    assert len(saved) == 1 and saved[0].read_bytes() == PNG

    # 총대 신청 확인 화면에 사진이 보이고, 사진 주소가 열림
    login(client, email=HOST)
    page = client.get(f"/pots/{pot.id}/requests/{part.id}")
    assert f'src="{part.image_path}"' in page.text
    img = client.get(part.image_path)
    assert img.status_code == 200
    assert img.content == PNG
    assert img.headers["content-type"] == "image/png"


@pytest.mark.parametrize("name,content,msg", [
    ("menu.exe", PNG, "jpg, png, gif, webp"),
    ("menu.png", b"not an image at all", "이미지 파일만"),
    ("menu.png", bytes.fromhex("89504e470d0a1a0a") + b"\x00" * (5 * 1024 * 1024), "5MB"),
])
def test_join_with_bad_photo_is_400(client, db, tmp_upload_dir, name, content, msg):
    pot = _host_pot(client, db)
    _member(client, db)
    res = _join_with_photo(client, pot, content, name)
    assert res.status_code == 400
    assert msg in res.text
    assert not (tmp_upload_dir / "participations").exists() or not any((tmp_upload_dir / "participations").iterdir())


def test_photo_removed_when_join_fails(client, db, tmp_upload_dir):
    pot = _host_pot(client, db)
    member = _member(client, db)
    member.balance = 0  # 잔액 부족으로 신청 실패
    db.commit()
    res = _join_with_photo(client, pot, PNG)
    assert res.status_code == 400
    assert not any((tmp_upload_dir / "participations").iterdir())


def test_photo_url_rules(client, db, tmp_upload_dir):
    assert client.get("/uploads/participations/" + "a" * 32 + ".png", follow_redirects=False).status_code == 303
    _member(client, db)
    assert client.get("/uploads/participations/" + "a" * 32 + ".png").status_code == 404  # 없는 파일
    assert client.get("/uploads/participations/..%2F..%2Fsecret.png").status_code == 404
    assert client.get("/uploads/participations/abc.png").status_code == 404
