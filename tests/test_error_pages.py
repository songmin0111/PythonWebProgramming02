"""#58 오류 화면 (404 · 403 · 400 · 500) 테스트"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models import Pot
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)


# 처리하지 못한 오류를 흉내 내는 테스트용 주소
@app.get("/_boom")
def _boom():
    raise RuntimeError("secret-trace-detail")


@app.get("/api/_boom")
def _api_boom():
    raise RuntimeError("secret-trace-detail")


def _is_error_page(res, status, text):
    assert res.status_code == status
    assert res.headers["content-type"].startswith("text/html")
    assert f"오류 {status}" in res.text
    assert text in res.text
    assert 'href="/pots"' in res.text  # 홈으로


def test_missing_pot_shows_404_page_with_message(client):
    res = client.get("/pots/9999")
    _is_error_page(res, 404, "존재하지 않는 팟이에요")
    assert "페이지를 찾을 수 없어요" in res.text


def test_unknown_address_shows_default_404_message(client):
    res = client.get("/no-such-page")
    _is_error_page(res, 404, "주소가 바뀌었거나 없어진 페이지예요.")
    assert "Not Found" not in res.text


def test_not_host_shows_403_page(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(), token_from="/pots/new")
    pot = db.scalar(select(Pot))
    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")

    res = client.get(f"/pots/{pot.id}/requests")
    _is_error_page(res, 403, "총대만 참여 신청을 관리할 수 있어요")
    assert "볼 수 없는 화면이에요" in res.text


def test_wrong_path_type_shows_400_page(client):
    res = client.get("/pots/abc")
    _is_error_page(res, 400, "요청을 처리할 수 없어요")


def test_login_required_still_redirects(client):
    res = client.get("/wallet", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"].startswith("/login")


def test_server_error_shows_500_page_without_trace():
    with TestClient(app, raise_server_exceptions=False) as c:
        res = c.get("/_boom")
    _is_error_page(res, 500, "잠시 후 다시 시도해 주세요.")
    assert "secret-trace-detail" not in res.text
    assert "RuntimeError" not in res.text


# ---------- /api는 JSON 그대로 ----------
@pytest.mark.parametrize("path, status, detail", [
    ("/api/me", 401, "로그인이 필요해요"),
    ("/api/no-such", 404, "Not Found"),
])
def test_api_errors_stay_json(client, path, status, detail):
    res = client.get(path)
    assert res.status_code == status
    assert res.json() == {"detail": detail}


def test_api_server_error_is_json_without_trace():
    with TestClient(app, raise_server_exceptions=False) as c:
        res = c.get("/api/_boom")
    assert res.status_code == 500
    assert res.json() == {"detail": "서버에 문제가 생겼어요"}
