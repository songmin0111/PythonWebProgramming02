from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.core.config import get_settings
from app.core.csrf import CSRF_COOKIE, form_token, new_cookie_value

# Jinja2 기본 자동 이스케이프 ({{ }} 값, XSS 방지)
templates = Jinja2Templates(directory="app/templates")


def render(request: Request, name: str, context: dict | None = None, status_code: int = 200):
    """템플릿 렌더링 + csrf_token 항상 주입 (화면은 이 함수로 렌더링)"""
    ctx = dict(context or {})
    cookie_value = request.cookies.get(CSRF_COOKIE)
    is_new = not cookie_value
    if is_new:
        cookie_value = new_cookie_value()
    ctx["csrf_token"] = form_token(cookie_value)
    response = templates.TemplateResponse(request, name, ctx, status_code=status_code)
    if is_new:
        response.set_cookie(
            CSRF_COOKIE, cookie_value, httponly=True, samesite="lax",
            secure=get_settings().cookie_secure, path="/",
        )
    return response
