"""루트 주소(/) 접속 시 이동 테스트 (#80)"""
from tests.conftest import login, signup


def test_root_redirects_to_login_when_logged_out(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


def test_root_redirects_to_pots_when_logged_in(client):
    signup(client)
    login(client)
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/pots"


def test_root_with_invalid_session_cookie_goes_to_login(client):
    client.cookies.set("dukpot_session", "not-a-real-session")
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


def test_root_not_in_openapi(client):
    assert "/" not in client.get("/openapi.json").json()["paths"]
