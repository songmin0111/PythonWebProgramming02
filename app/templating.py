from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.core.config import get_settings
from app.core.csrf import CSRF_COOKIE, form_token, new_cookie_value

# Jinja2는 기본으로 {{ }} 값을 자동 이스케이프해서 XSS를 막아줘요.
templates = Jinja2Templates(directory="app/templates")


def render(request: Request, name: str, context: dict | None = None, status_code: int = 200):
    """템플릿을 그리면서 CSRF 토큰(csrf_token)을 항상 넣어 줘요. 화면은 이 함수로 그려요."""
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
