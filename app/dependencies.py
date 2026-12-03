"""여러 라우터 공통 로그인 검사 (팟, 지갑 등 다른 기능에서도 재사용)

    # 화면(HTML) 주소: 비로그인 시 로그인 화면으로 이동
    @router.get("/pots")
    def pots(user: User = Depends(require_login)): ...

    # /api 아래 JSON 주소: 비로그인 시 401과 JSON 오류 메시지
    @router.get("/api/me")
    def me(user: User = Depends(require_login_api)): ...
"""
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db  # noqa: F401  (다른 모듈에서 재사용)
from app.models import User
from app.services import session as session_service


class LoginRequired(Exception):
    def __init__(self, next_url: str = ""):
        self.next_url = next_url


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """로그인 시 User, 아니면 None (로그인 여부에 따라 화면만 다를 때 사용)"""
    return session_service.get_user_by_token(db, request.cookies.get(session_service.SESSION_COOKIE))


def require_login(request: Request, user: User | None = Depends(get_current_user)) -> User:
    """로그인 필수. 아니면 로그인 화면으로 이동"""
    if user is None:
        next_url = ""
        if request.method == "GET":
            next_url = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        raise LoginRequired(next_url)
    return user


def login_required_handler(request: Request, exc: LoginRequired) -> RedirectResponse:
    target = "/login" + (f"?next={quote(exc.next_url, safe='')}" if exc.next_url else "")
    return RedirectResponse(target, status_code=303)


def require_login_api(user: User | None = Depends(get_current_user)) -> User:
    """/api 아래 JSON용. 화면 이동 대신 401 응답 (JavaScript에서 처리)"""
    if user is None:
        raise HTTPException(status_code=401, detail="로그인이 필요해요")
    return user
