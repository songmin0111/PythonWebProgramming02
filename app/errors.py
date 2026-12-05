"""오류 화면 (404 · 403 · 400 · 500)

화면 주소에서 오류가 나면 JSON 글자 대신 error.html로 안내하고,
/api 아래 JSON 주소는 지금처럼 {"detail": ...} JSON으로 응답해요.
"""
import logging

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.templating import render

logger = logging.getLogger(__name__)

# 상태 코드별 제목과 기본 안내 (라우터가 한국어 문구를 주면 그 문구를 보여 줌)
ERROR_TEXT = {
    400: ("요청을 처리할 수 없어요", "입력한 내용이나 주소를 다시 확인해 주세요."),
    403: ("볼 수 없는 화면이에요", "이 화면을 볼 권한이 없어요."),
    404: ("페이지를 찾을 수 없어요", "주소가 바뀌었거나 없어진 페이지예요."),
    405: ("요청을 처리할 수 없어요", "이 주소에서는 할 수 없는 요청이에요."),
    500: ("잠시 문제가 생겼어요", "잠시 후 다시 시도해 주세요."),
}


def _is_api(request: Request) -> bool:
    return request.url.path == "/api" or request.url.path.startswith("/api/")


def _has_korean(text: str) -> bool:
    return any("가" <= ch <= "힣" for ch in text)


def error_page(request: Request, status_code: int, detail: str = "", headers: dict | None = None):
    """오류 화면 응답. detail이 한국어가 아니면(Not Found 등 기본 문구) 상태 코드별 기본 안내로 바꿈"""
    title, default_message = ERROR_TEXT.get(
        status_code, ERROR_TEXT[500] if status_code >= 500 else ERROR_TEXT[400]
    )
    message = detail if isinstance(detail, str) and _has_korean(detail) else default_message
    response = render(
        request,
        "error.html",
        {"status_code": status_code, "title": title, "message": message},
        status_code=status_code,
    )
    for key, value in (headers or {}).items():
        response.headers[key] = value
    return response


async def _http_error(request: Request, exc: StarletteHTTPException):
    if _is_api(request):
        return await http_exception_handler(request, exc)
    return error_page(request, exc.status_code, exc.detail, getattr(exc, "headers", None))


async def _validation_error(request: Request, exc: RequestValidationError):
    # 주소의 번호 자리에 글자가 들어오는 등 형식이 틀린 요청
    if _is_api(request):
        return await request_validation_exception_handler(request, exc)
    return error_page(request, 400)


async def _server_error(request: Request, exc: Exception):
    # 오류 내용(트레이스)은 서버 로그에만 남기고 화면에는 보여 주지 않음
    logger.exception("처리하지 못한 오류: %s %s", request.method, request.url.path)
    if _is_api(request):
        return JSONResponse({"detail": "서버에 문제가 생겼어요"}, status_code=500)
    return error_page(request, 500)


def register_error_pages(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _server_error)
