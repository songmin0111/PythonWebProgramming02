from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database import get_db
from app.models import Dorm
from app.schemas.auth import PASSWORD_MAX, SignupForm
from app.services import auth as auth_service
from app.services import session as session_service
from app.templating import templates

router = APIRouter()
DORMS = [d.value for d in Dorm]


def _msg(err: dict) -> str:
    return err["msg"].removeprefix("Value error, ")


def _signup_page(request: Request, status: int = 200, errors=None, values=None):
    return templates.TemplateResponse(
        request,
        "signup.html",
        {"dorms": DORMS, "errors": errors or {}, "values": values or {}},
        status_code=status,
    )


@router.get("/signup")
def signup_page(request: Request):
    return _signup_page(request)


@router.post("/signup")
def signup(
    request: Request,
    school_email: str = Form(""),
    password: str = Form(""),
    nickname: str = Form(""),
    dorm: str = Form(""),
    db: Session = Depends(get_db),
):
    # 비밀번호는 다시 화면에 채워 넣지 않아요 (values에서 제외).
    values = {"school_email": school_email, "nickname": nickname, "dorm": dorm}
    try:
        data = SignupForm(school_email=school_email, password=password, nickname=nickname, dorm=dorm)
    except ValidationError as e:
        # 필드별 오류. 여러 필드를 가로지르는 검사(model_validator)는 loc이 비어 있어요.
        errors = {}
        for err in e.errors():
            errors[err["loc"][0] if err["loc"] else "password"] = _msg(err)
        return _signup_page(request, 400, errors, values)
    try:
        auth_service.signup(db, data)
    except auth_service.EmailAlreadyRegistered:
        return _signup_page(request, 400, {"school_email": "이미 가입된 이메일이에요"}, values)
    return RedirectResponse("/login", status_code=303)  # 로그인 화면은 4단계에서 만들어요


# ---------- 로그인 / 로그아웃 ----------
LOGIN_ERROR = "이메일 또는 비밀번호가 맞지 않아요"  # 어떤 경우든 같은 메시지 (계정 존재 여부 숨김)
AFTER_LOGIN = "/pots"  # 로그인 후 이동 (팟 목록, 다른 담당 화면)


def _login_page(request: Request, status: int = 200, error: str = "", email: str = ""):
    return templates.TemplateResponse(
        request, "login.html", {"error": error, "email": email}, status_code=status
    )


@router.get("/login")
def login_page(request: Request):
    return _login_page(request)


@router.post("/login")
def login(
    request: Request,
    school_email: str = Form(""),
    password: str = Form(""),
    db: Session = Depends(get_db),
):
    user = auth_service.authenticate(db, school_email, password[:PASSWORD_MAX])
    if user is None:
        return _login_page(request, 401, LOGIN_ERROR, school_email)

    # 세션 재발급: 요청에 딸려 온 예전 세션은 지우고 새 토큰을 발급해요 (세션 고정 공격 방지).
    session_service.delete_session(db, request.cookies.get(session_service.SESSION_COOKIE))
    token = session_service.create_session(db, user)

    response = RedirectResponse(AFTER_LOGIN, status_code=303)
    response.set_cookie(
        session_service.SESSION_COOKIE,
        token,
        max_age=int(session_service.SESSION_TTL.total_seconds()),
        httponly=True,  # JavaScript가 쿠키를 못 읽어서 XSS로 훔치기 어려워요
        samesite="lax",  # 다른 사이트에서 보낸 POST에는 쿠키를 안 실어요
        secure=get_settings().cookie_secure,  # 배포(HTTPS)에서는 True
        path="/",
    )
    return response


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    session_service.delete_session(db, request.cookies.get(session_service.SESSION_COOKIE))
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(session_service.SESSION_COOKIE, path="/")
    return response
