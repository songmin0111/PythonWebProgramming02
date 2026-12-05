import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.core.config import get_settings
from app.core.csrf import CSRF_COOKIE, form_token, new_cookie_value
from app.core.timeutil import as_utc

# Jinja2 기본 자동 이스케이프 ({{ }} 값, XSS 방지)
templates = Jinja2Templates(directory="app/templates")

KST = timezone(timedelta(hours=9))


def won(value: int) -> str:
    """4000 → 4,000원"""
    return f"{value:,}원"


def points(value: int) -> str:
    """111500 → 111,500P"""
    return f"{value:,}P"


def deadline_text(deadline: datetime) -> str:
    """마감 시각 → 마감 32분 전 / 마감 6시간 전 / 내일 마감 / 12/9 마감 (시간대 없는 값은 UTC로 간주)"""
    deadline = as_utc(deadline)
    now = datetime.now(timezone.utc)
    remain = deadline - now
    if remain <= timedelta(0):
        return "마감됨"
    if remain < timedelta(hours=1):
        return f"마감 {max(1, int(remain.total_seconds() // 60))}분 전"
    if remain < timedelta(hours=24):
        return f"마감 {int(remain.total_seconds() // 3600)}시간 전"
    # 24시간 이상 남은 경우: 날짜(KST) 기준
    days = (deadline.astimezone(KST).date() - now.astimezone(KST).date()).days
    if days == 1:
        return "내일 마감"
    local = deadline.astimezone(KST)
    return f"{local.month}/{local.day} 마감"


def _to_kst(value: datetime) -> datetime:
    """시간대 없는 값은 UTC로 간주 후 KST 변환"""
    return as_utc(value).astimezone(KST)


def deadline_clock(value: datetime | None) -> str:
    """마감 시각 → 12월 3일 18:00 (KST), 값 없으면 빈 문자열"""
    if value is None:
        return ""
    local = _to_kst(value)
    return f"{local.month}월 {local.day}일 {local:%H:%M}"


def hhmm(value: datetime | None) -> str:
    """시각 → 18:05 (KST), 값 없으면 빈 문자열"""
    if value is None:
        return ""
    return f"{_to_kst(value):%H:%M}"


def month_day(value: datetime | None) -> str:
    """날짜 → 12.01 (KST, 월은 앞 0 없음), 값 없으면 빈 문자열"""
    if value is None:
        return ""
    local = _to_kst(value)
    return f"{local.month}.{local.day:02d}"


def datetime_local(value: datetime | None) -> str:
    """datetime-local 입력 칸 초기값 → 2026-12-05T20:00 (KST), 값 없으면 빈 문자열"""
    if value is None:
        return ""
    return f"{_to_kst(value):%Y-%m-%dT%H:%M}"


def link_text(url: str | None) -> str:
    """상품 링크 표시용: https:// · www. · 끝의 / 를 떼서 짧게 (baemin.me/xk3Ab9)"""
    if not url:
        return ""
    text = url.split("://", 1)[-1]
    text = text.removeprefix("www.")
    return text.rstrip("/")


def safe_link(url: str | None) -> str | None:
    """링크로 걸어도 되는 주소만 돌려줌: http:// · https://로 시작할 때만 (javascript: 등은 None)"""
    if not url:
        return None
    url = url.strip()
    if url.lower().startswith(("http://", "https://")):
        return url
    return None


def _asset_version() -> str:
    """정적 파일(app.js, app.css) 내용 해시. 주소 뒤 ?v=로 붙여서 파일이 바뀌면 브라우저가 새로 받게 함"""
    digest = hashlib.md5()
    static_dir = Path(__file__).resolve().parent / "static"
    for name in ("app.js", "dist/app.css"):
        path = static_dir / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:8]


templates.env.globals["asset_version"] = _asset_version()

templates.env.filters.update(
    won=won, points=points, deadline_text=deadline_text, deadline_clock=deadline_clock, hhmm=hhmm,
    datetime_local=datetime_local, month_day=month_day, link_text=link_text,
    safe_link=safe_link,
)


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
