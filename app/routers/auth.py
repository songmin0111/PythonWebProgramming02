from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Dorm
from app.schemas.auth import SignupForm
from app.services import auth as auth_service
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
