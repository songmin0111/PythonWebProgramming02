from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.csrf import verify_csrf
from app.core.redirects import safe_next
from app.database import get_db
from app.models import Dorm
from app.schemas.auth import PASSWORD_MAX, SignupForm
from app.services import auth as auth_service
from app.services import login_throttle
from app.services import session as session_service
from app.templating import render

router = APIRouter()
DORMS = [d.value for d in Dorm]

LOGIN_ERROR = "이메일 또는 비밀번호가 맞지 않아요"  # 어떤 경우든 같은 메시지 (계정 존재 여부 숨김)
LOCKED_ERROR = "로그인 시도가 너무 많아요. 10분 뒤에 다시 시도해 주세요"
AFTER_LOGIN = "/pots"  # 로그인 후 기본 이동 (팟 목록, 다른 담당 화면)


def _msg(err: dict) -> str:
    return err["msg"].removeprefix("Value error, ")


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ---------- 회원가입 ----------
def _signup_page(request: Request, status: int = 200, errors=None, values=None):
    return render(
        request, "signup.html",
        {"dorms": DORMS, "errors": errors or {}, "values": values or {}},
        status_code=status,
    )


@router.get("/signup")
def signup_page(request: Request):
    return _signup_page(request)


@router.post("/signup", dependencies=[Depends(verify_csrf)])
def signup(
    request: Request,
    school_email: str = Form(""),
    password: str = Form(""),
    password_confirm: str = Form(""),
    nickname: str = Form(""),
    dorm: str = Form(""),
    db: Session = Depends(get_db),
):
    # 비밀번호는 다시 화면에 채워 넣지 않아요 (values에서 제외).
    values = {"school_email": school_email, "nickname": nickname, "dorm": dorm}
    try:
        data = SignupForm(
            school_email=school_email,
            password=password,
            password_confirm=password_confirm,
            nickname=nickname,
            dorm=dorm,
        )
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
    return RedirectResponse("/login", status_code=303)


# ---------- 로그인 / 로그아웃 ----------
def _login_page(request: Request, status: int = 200, error: str = "", email: str = "", next_url: str = ""):
    return render(
        request, "login.html",
        {"error": error, "email": email, "next": next_url},
        status_code=status,
    )


@router.get("/login")
def login_page(request: Request, next: str = ""):
    return _login_page(request, next_url=safe_next(next, ""))


@router.post("/login", dependencies=[Depends(verify_csrf)])
def login(
    request: Request,
    school_email: str = Form(""),
    password: str = Form(""),
    next: str = Form(""),
    db: Session = Depends(get_db),
):
    email = school_email.strip().lower()
    ip = _client_ip(request)
    next_url = safe_next(next, "")

    # 너무 많이 틀렸으면 비밀번호 검사 전에 막아요 (없는 이메일에도 똑같이 적용).
    if login_throttle.is_locked(db, email, ip):
        return _login_page(request, 429, LOCKED_ERROR, school_email, next_url)

    user = auth_service.authenticate(db, email, password[:PASSWORD_MAX])
    if user is None:
        login_throttle.record_failure(db, email, ip)
        return _login_page(request, 401, LOGIN_ERROR, school_email, next_url)

    login_throttle.clear(db, email, ip)
    # 세션 재발급: 요청에 딸려 온 예전 세션은 지우고 새 토큰을 발급해요 (세션 고정 공격 방지).
    session_service.delete_session(db, request.cookies.get(session_service.SESSION_COOKIE))
    token = session_service.create_session(db, user)

    response = RedirectResponse(safe_next(next, AFTER_LOGIN), status_code=303)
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


@router.post("/logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request, db: Session = Depends(get_db)):
    session_service.delete_session(db, request.cookies.get(session_service.SESSION_COOKIE))
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(session_service.SESSION_COOKIE, path="/")
    return response
