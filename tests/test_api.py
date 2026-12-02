"""/api 아래 JSON 주소와 헤더 CSRF 검사."""
from fastapi import Depends

from app.core.csrf import CSRF_HEADER, verify_csrf_header
from app.main import app
from tests.conftest import VALID, csrf_token, login, signup


# 값을 바꾸는 JSON 주소를 흉내 내는 테스트용 주소
@app.post("/api/_echo", dependencies=[Depends(verify_csrf_header)])
def _echo():
    return {"ok": True}


def test_me_requires_login_returns_401_json(client):
    res = client.get("/api/me")
    assert res.status_code == 401
    assert res.json() == {"detail": "로그인이 필요해요"}


def test_me_returns_my_info_without_password(client):
    signup(client)
    login(client)
    res = client.get("/api/me")
    assert res.status_code == 200
    body = res.json()
    assert body["school_email"] == VALID["school_email"]
    assert body["nickname"] == VALID["nickname"]
    assert body["dorm"] == VALID["dorm"]
    assert body["balance"] == 100_000
    assert "password_hash" not in body


def test_header_csrf_missing_is_403(client):
    csrf_token(client)  # CSRF 쿠키만 받아 둬요
    res = client.post("/api/_echo")
    assert res.status_code == 403


def test_header_csrf_wrong_is_403(client):
    csrf_token(client)
    res = client.post("/api/_echo", headers={CSRF_HEADER: "wrong"})
    assert res.status_code == 403


def test_header_csrf_ok(client):
    token = csrf_token(client)
    res = client.post("/api/_echo", headers={CSRF_HEADER: token})
    assert res.status_code == 200


def test_page_has_csrf_meta_tag(client):
    html = client.get("/login").text
    assert '<meta name="csrf-token" content="' in html


def test_swagger_is_korean(client):
    spec = client.get("/openapi.json").json()
    assert spec["paths"]["/signup"]["post"]["summary"] == "회원가입 처리"
    assert spec["paths"]["/api/me"]["get"]["summary"] == "내 정보 조회"
