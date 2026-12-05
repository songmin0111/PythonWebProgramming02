"""#75 팟 상세의 확정 참여자 상품 링크 표시 테스트"""
from app.models import ParticipationStatus
from app.templating import safe_link
from tests.conftest import login, signup
from tests.pot_helpers import ensure_pot_templates  # noqa: F401 (autouse fixture)
from tests.test_concurrency import _member, _pot, _user

ACCEPTED = ParticipationStatus.ACCEPTED.value


def _pot_with_links(db, links: dict[str, str | None]):
    """확정 참여자마다 링크를 달아 둔 팟. links: 이메일 -> 링크"""
    host = _user(db, "host1234@duksung.ac.kr")
    pot = _pot(db, host)
    for email, link in links.items():
        part = _member(db, pot, _user(db, email), ACCEPTED)
        part.link = link
    db.commit()
    return pot


def _login_viewer(client):
    signup(client, school_email="viewer12@duksung.ac.kr", nickname="보는덕새")
    login(client, email="viewer12@duksung.ac.kr")


def test_detail_shows_https_link_of_accepted_member_when_logged_in(client, db):
    pot = _pot_with_links(db, {"member01@duksung.ac.kr": "https://baemin.me/xk3Ab9"})
    _login_viewer(client)

    res = client.get(f"/pots/{pot.id}")

    assert res.status_code == 200
    assert 'href="https://baemin.me/xk3Ab9"' in res.text
    assert 'rel="noopener noreferrer"' in res.text
    assert "baemin.me/xk3Ab9" in res.text


def test_detail_hides_link_when_logged_out(client, db):
    pot = _pot_with_links(db, {"member01@duksung.ac.kr": "https://baemin.me/xk3Ab9"})

    res = client.get(f"/pots/{pot.id}")

    assert res.status_code == 200
    assert "baemin.me/xk3Ab9" not in res.text


def test_detail_does_not_render_unsafe_link(client, db):
    # 예전 데이터처럼 검증을 거치지 않은 링크가 저장돼 있어도 링크로 만들지 않음
    pot = _pot_with_links(db, {
        "member01@duksung.ac.kr": "javascript:alert(1)",
        "member02@duksung.ac.kr": "JavaScript:alert(2)",
        "member03@duksung.ac.kr": "data:text/html,hi",
    })
    _login_viewer(client)

    res = client.get(f"/pots/{pot.id}")

    assert res.status_code == 200
    text = res.text.lower()
    assert "javascript:" not in text
    assert "data:text/html" not in text


def test_detail_shows_nothing_for_member_without_link(client, db):
    pot = _pot_with_links(db, {"member01@duksung.ac.kr": None, "member02@duksung.ac.kr": ""})
    _login_viewer(client)

    res = client.get(f"/pots/{pot.id}")

    assert res.status_code == 200
    assert 'target="_blank"' not in res.text


def test_safe_link_filter():
    assert safe_link("https://a.com/x") == "https://a.com/x"
    assert safe_link("HTTP://a.com") == "HTTP://a.com"
    assert safe_link("  https://a.com  ") == "https://a.com"
    for bad in (None, "", "javascript:alert(1)", "//evil.com", "ftp://a.com", "data:text/html,hi"):
        assert safe_link(bad) is None
