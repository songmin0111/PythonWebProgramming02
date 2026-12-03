"""CSRF 방어: 서명된 이중 제출(double submit) 방식

- 서버가 무작위 값을 HttpOnly 쿠키(dukpot_csrf)로 발급
- 폼에는 그 값을 SECRET_KEY로 서명한 토큰을 숨김 필드로 삽입
- POST 시 쿠키 값으로 다시 서명한 값과 폼 토큰이 같을 때만 통과
타 사이트는 쿠키 값을 알 수 없어 올바른 토큰 생성 불가
"""
import hashlib
import hmac
import secrets

from fastapi import Form, Header, HTTPException, Request

from app.core.config import get_settings

CSRF_COOKIE = "dukpot_csrf"
CSRF_HEADER = "X-CSRF-Token"  # fetch 요청에서 토큰을 싣는 헤더 이름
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
    """화면 폼 POST 라우트에 Depends로 연결. 실패 시 403"""
    if not is_valid(request.cookies.get(CSRF_COOKIE), csrf_token):
        raise HTTPException(status_code=403, detail=CSRF_ERROR)


def verify_csrf_header(
    request: Request,
    x_csrf_token: str = Header("", alias=CSRF_HEADER, description="화면의 <meta name=\"csrf-token\"> 값"),
) -> None:
    """/api 아래 JSON POST·PATCH·DELETE용. 폼 대신 헤더로 토큰 수신, 실패 시 403"""
    if not is_valid(request.cookies.get(CSRF_COOKIE), x_csrf_token):
        raise HTTPException(status_code=403, detail=CSRF_ERROR)
