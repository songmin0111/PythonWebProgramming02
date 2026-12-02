"""여러 라우터가 같이 쓰는 의존성. 다른 기능(팟, 지갑 등)도 이걸 그대로 가져다 써요.

    # 화면(HTML)을 돌려주는 주소: 로그인 안 했으면 로그인 화면으로 보내요.
    @router.get("/pots")
    def pots(user: User = Depends(require_login)): ...

    # /api 아래 JSON 주소: 로그인 안 했으면 401과 오류 메시지(JSON)를 줘요.
    @router.get("/api/me")
    def me(user: User = Depends(require_login_api)): ...
"""
from urllib.parse import quote

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db  # noqa: F401  (다른 곳에서 여기서 가져다 써도 돼요)
from app.models import User
from app.services import session as session_service


class LoginRequired(Exception):
    def __init__(self, next_url: str = ""):
        self.next_url = next_url


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """로그인했으면 User, 아니면 None. (로그인 여부에 따라 화면만 다르게 할 때)"""
    return session_service.get_user_by_token(db, request.cookies.get(session_service.SESSION_COOKIE))


def require_login(request: Request, user: User | None = Depends(get_current_user)) -> User:
    """로그인이 꼭 필요한 곳. 아니면 로그인 화면으로 보내요."""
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
    """/api 아래 JSON 주소용. 화면 이동 대신 401을 돌려줘서 JavaScript가 처리하게 해요."""
    if user is None:
        raise HTTPException(status_code=401, detail="로그인이 필요해요")
    return user
