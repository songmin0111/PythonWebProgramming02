"""CSRF 방어: '서명된 이중 제출(double submit)' 방식.

- 서버가 무작위 값을 HttpOnly 쿠키(dukpot_csrf)로 줘요.
- 폼에는 그 값을 SECRET_KEY로 서명한 토큰을 숨겨서 넣어요.
- POST가 오면 '쿠키 값으로 다시 서명한 것'과 '폼 토큰'이 같을 때만 통과시켜요.
다른 사이트는 우리 쿠키 값을 알 수 없어서 올바른 폼 토큰을 만들 수 없어요.
"""
import hashlib
import hmac
import secrets

from fastapi import Form, Header, HTTPException, Request

from app.core.config import get_settings

CSRF_COOKIE = "dukpot_csrf"
CSRF_HEADER = "X-CSRF-Token"  # JavaScript(fetch)로 보낼 때 토큰을 싣는 헤더 이름
CSRF_ERROR = "잘못된 요청이에요. 페이지를 새로고침한 뒤 다시 시도해 주세요."


def new_cookie_value() -> str:
    return secrets.token_urlsafe(32)


def form_token(cookie_value: str) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(key, cookie_value.encode(), hashlib.sha256).hexdigest()


def is_valid(cookie_value: str | None, token: str | None) -> bool:
    if not cookie_value or not token:
        return False
    return hmac.compare_digest(form_token(cookie_value), token)  # 시간차 공격 방지용 비교


def verify_csrf(request: Request, csrf_token: str = Form("", description="화면에 숨겨진 CSRF 토큰")) -> None:
    """화면 폼으로 받는 POST 라우트에 Depends로 붙여요. 실패하면 403."""
    if not is_valid(request.cookies.get(CSRF_COOKIE), csrf_token):
        raise HTTPException(status_code=403, detail=CSRF_ERROR)


def verify_csrf_header(
    request: Request,
    x_csrf_token: str = Header("", alias=CSRF_HEADER, description="화면의 <meta name=\"csrf-token\"> 값"),
) -> None:
    """/api 아래 JSON용 POST·PATCH·DELETE에 붙여요. 폼 대신 헤더로 토큰을 받아요. 실패하면 403."""
    if not is_valid(request.cookies.get(CSRF_COOKIE), x_csrf_token):
        raise HTTPException(status_code=403, detail=CSRF_ERROR)
