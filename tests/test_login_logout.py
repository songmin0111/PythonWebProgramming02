import pytest

from app.core.redirects import safe_next
from app.models import LoginFailure, UserSession
from app.services import login_throttle
from tests.conftest import VALID, csrf_token, login, post_form, signup

ERROR = "이메일 또는 비밀번호가 맞지 않아요"


@pytest.fixture
def registered(client):
    assert signup(client).status_code == 303


def test_login_success_sets_secure_session_cookie(client, registered, db):
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/pots"

    cookie = r.headers["set-cookie"].lower()
    assert "dukpot_session=" in cookie
    assert "httponly" in cookie
    assert "samesite=lax" in cookie

    token = client.cookies.get("dukpot_session")
    row = db.query(UserSession).one()
    assert row.token_hash != token  # DB에는 토큰 원문이 아니라 해시만


def test_login_is_case_insensitive_on_email(client, registered):
    assert login(client, email="A1234567@DUKSUNG.AC.KR").status_code == 303


def test_wrong_password_and_unknown_email_give_same_message(client, registered):
    wrong_pw = login(client, password="wrongpass1")
    unknown = login(client, email="nobody@duksung.ac.kr")
    assert wrong_pw.status_code == unknown.status_code == 401
    assert ERROR in wrong_pw.text and ERROR in unknown.text


def test_empty_login_fails_without_error_page(client, registered):
    r = login(client, email="", password="")
    assert r.status_code == 401 and ERROR in r.text


def test_failed_login_does_not_create_session(client, registered, db):
    login(client, password="wrongpass1")
    assert db.query(UserSession).count() == 0
    assert client.cookies.get("dukpot_session") is None


def test_login_reissues_session_token(client, registered, db):
    login(client)
    first = client.cookies.get("dukpot_session")
    login(client)
    second = client.cookies.get("dukpot_session")
    assert first != second
    assert db.query(UserSession).count() == 1  # 이전 세션은 지워져요


def test_login_without_csrf_forbidden(client, registered):
    r = client.post("/login", data={"school_email": VALID["school_email"], "password": VALID["password"]})
    assert r.status_code == 403


def test_logout_deletes_session_and_cookie(client, registered, db):
    login(client)
    old_token = client.cookies.get("dukpot_session")
    r = client.post("/logout", data={"csrf_token": csrf_token(client, "/login")}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert db.query(UserSession).count() == 0
    assert client.cookies.get("dukpot_session") is None

    # 예전 쿠키를 그대로 다시 써도 이미 무효여야 해요
    client.cookies.set("dukpot_session", old_token)
    assert client.get("/_protected", follow_redirects=False).status_code == 303


def test_logout_requires_post_and_csrf(client, registered):
    login(client)
    assert client.get("/logout").status_code == 405  # GET은 허용 안 함
    assert client.post("/logout").status_code == 403  # CSRF 토큰 없음
    assert client.get("/_protected").status_code == 200  # 아직 로그인 상태


def test_protected_page_redirects_anonymous_to_login(client):
    r = client.get("/_protected", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login?next=%2F_protected"


def test_protected_page_works_after_login(client, registered):
    login(client)
    r = client.get("/_protected")
    assert r.status_code == 200 and r.json() == {"nickname": "솜이"}


def test_forged_session_cookie_is_not_accepted(client):
    client.cookies.set("dukpot_session", "forged-token")
    assert client.get("/_protected", follow_redirects=False).status_code == 303


def test_login_redirects_to_safe_next(client, registered):
    assert login(client, next="/_protected").headers["location"] == "/_protected"


@pytest.mark.parametrize("evil", ["https://evil.com", "//evil.com", "/\\evil.com", "javascript:alert(1)"])
def test_open_redirect_blocked_on_login(client, registered, evil):
    assert login(client, next=evil).headers["location"] == "/pots"


@pytest.mark.parametrize(
    "value, expected",
    [
        ("/pots?page=2", "/pots?page=2"),
        ("https://evil.com", "/pots"),
        ("//evil.com", "/pots"),
        ("/\\evil.com", "/pots"),
        ("/ok\r\nSet-Cookie: x=1", "/pots"),
        ("", "/pots"),
        (None, "/pots"),
        ("/" + "a" * 300, "/pots"),
    ],
)
def test_safe_next(value, expected):
    assert safe_next(value) == expected


def test_too_many_failures_lock_login(client, registered):
    for _ in range(login_throttle.MAX_FAILURES):
        assert login(client, password="wrongpass1").status_code == 401
    assert login(client, password="wrongpass1").status_code == 429
    assert login(client).status_code == 429  # 올바른 비밀번호도 잠겨 있는 동안은 거부


def test_lock_applies_per_email_not_globally(client, registered):
    for _ in range(login_throttle.MAX_FAILURES):
        login(client, password="wrongpass1")
    assert login(client, email="other@duksung.ac.kr").status_code == 401  # 다른 이메일은 영향 없음


def test_successful_login_clears_failures(client, registered, db):
    for _ in range(login_throttle.MAX_FAILURES - 1):
        login(client, password="wrongpass1")
    assert login(client).status_code == 303
    assert db.query(LoginFailure).count() == 0


def test_login_page_renders(client):
    r = client.get("/login")
    assert r.status_code == 200 and "학교 이메일" in r.text and "회원가입" in r.text


def test_password_never_shown_in_login_error_page(client, registered):
    r = login(client, password="secret-attempt1")
    assert "secret-attempt1" not in r.text
