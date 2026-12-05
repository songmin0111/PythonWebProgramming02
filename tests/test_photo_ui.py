"""#56 신청 확인 · 수락 대기 · 팟 상세의 상품 사진과 링크 표시 테스트"""
import pytest
from sqlalchemy import select

from app.models import Participation, ParticipationStatus, Pot, User
from app.templating import link_text
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)

HOST = "host1234@duksung.ac.kr"
MEMBER = "member12@duksung.ac.kr"
PHOTO = "/uploads/participations/" + "a" * 32 + ".png"
LINK = "https://baemin.me/xk3Ab9"


def _setup(client, db, status=ParticipationStatus.PENDING.value, photo=PHOTO, link=LINK):
    """총대 팟 + 참여자 신청 하나 (사진·링크는 DB에 바로 넣음). 끝나면 참여자로 로그인된 상태"""
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    post_form(client, "/pots", _valid_pot_form(), token_from="/pots/new")
    pot = db.scalar(select(Pot))
    signup(client, school_email=MEMBER, nickname="모카")
    login(client, email=MEMBER)
    member = db.scalar(select(User).where(User.school_email == MEMBER))
    part = Participation(pot_id=pot.id, user_id=member.id, item_total=13000, held_amount=17000,
                         status=status, image_path=photo, link=link)
    db.add(part)
    db.commit()
    return pot, part


@pytest.mark.parametrize("url, text", [
    ("https://baemin.me/xk3Ab9", "baemin.me/xk3Ab9"),
    ("http://www.coupang.com/vp/1/", "coupang.com/vp/1"),
    (None, ""),
])
def test_link_text(url, text):
    assert link_text(url) == text


# ---------- 16 신청 확인 ----------
def test_request_page_shows_photo_and_link(client, db):
    pot, part = _setup(client, db)
    login(client, email=HOST)
    html = client.get(f"/pots/{pot.id}/requests/{part.id}").text
    assert "모카님이 올린 상품 정보" in html
    assert f'data-photo-open="{PHOTO}"' in html
    assert "확대" in html
    assert "data-photo-dialog" in html
    assert ">baemin.me/xk3Ab9<" in html
    assert "링크 열기" in html
    assert 'rel="noopener noreferrer"' in html


def test_request_page_without_photo_and_link(client, db):
    pot, part = _setup(client, db, photo=None, link=None)
    login(client, email=HOST)
    html = client.get(f"/pots/{pot.id}/requests/{part.id}").text
    assert "사진<br>없음" in html
    assert "링크를 남기지 않았어요" in html
    assert "사진·링크는 선택이라" in html
    assert "data-photo-open" not in html
    assert "링크 열기" not in html


# ---------- 09 수락 대기 ----------
def test_joined_page_shows_my_photo_and_link(client, db):
    pot, _ = _setup(client, db)
    html = client.get(f"/pots/{pot.id}/joined").text
    assert "상품 사진" in html
    assert f'data-photo-open="{PHOTO}"' in html
    assert ">baemin.me/xk3Ab9<" in html


def test_joined_page_hides_rows_without_photo_and_link(client, db):
    pot, _ = _setup(client, db, photo=None, link=None)
    html = client.get(f"/pots/{pot.id}/joined").text
    assert "상품 사진" not in html
    assert "상품 링크" not in html
    assert "data-photo-dialog" not in html


# ---------- 07 팟 상세 ----------
def test_detail_shows_accepted_member_photo_when_logged_in(client, db):
    pot, _ = _setup(client, db, status=ParticipationStatus.ACCEPTED.value)
    html = client.get(f"/pots/{pot.id}").text
    assert f'data-photo-open="{PHOTO}"' in html
    assert "사진을 누르면 크게 볼 수 있어요" in html


def test_detail_hides_photo_for_pending_or_logged_out(client, db):
    pot, part = _setup(client, db)  # 대기 신청 사진은 확정 주문 줄에 없음
    assert "data-photo-open" not in client.get(f"/pots/{pot.id}").text

    part.status = ParticipationStatus.ACCEPTED.value
    db.commit()
    client.cookies.clear()  # 로그아웃 상태
    html = client.get(f"/pots/{pot.id}").text
    assert "data-photo-open" not in html
    assert "사진을 누르면 크게 볼 수 있어요" not in html
