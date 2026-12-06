from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import models  # noqa: F401  (모델을 불러와야 Base가 표를 알아요)
from app.database import Base, SessionLocal, engine, migrate_sqlite_schema
from app.dependencies import LoginRequired, get_current_user, login_required_handler
from app.errors import register_error_pages
from app.models import User
from app.routers import api, auth, me, pots, uploads, wallet
from app.services.pots import expire_overdue_pots


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)  # 서버가 켜질 때 표가 없으면 만들어요
    migrate_sqlite_schema()
    yield


DESCRIPTION = """
덕성여대 기숙사 공동구매 서비스 **덕팟**의 서버 주소 목록입니다.

- **인증 (화면)**: HTML 화면을 돌려주거나 다른 화면으로 이동(303)시킵니다. 폼으로 보내는 POST에는 숨겨진 `csrf_token`이 꼭 있어야 합니다.
- **JSON API**: `/api` 아래 주소입니다. 화면에서 JavaScript(fetch)로 부릅니다. 값을 바꾸는 요청은 `X-CSRF-Token` 헤더가 필요합니다.
- 로그인은 브라우저 쿠키로 유지됩니다. 같은 브라우저에서 로그인한 뒤 이 화면에서 "Try it out"을 누르면 로그인한 상태로 시험할 수 있습니다.
"""

TAGS = [
    {"name": "인증 (화면)", "description": "회원가입 · 로그인 · 로그아웃"},
    {"name": "지갑·충전 (화면)", "description": "지갑 · 거래 원장 · 토스페이먼츠 테스트 결제로 포인트 충전"},
    {"name": "마이 (화면)", "description": "참여 중 · 내가 연 팟 · 완료 내역"},
    {"name": "JSON API", "description": "새로고침 없이 화면 일부를 바꿀 때 쓰는 JSON 주소"},
    {"name": "상태 확인", "description": "서버가 살아 있는지 확인"},
]

app = FastAPI(title="덕팟", description=DESCRIPTION, openapi_tags=TAGS, lifespan=lifespan)

# 마감 지난 팟 확인을 건너뛰는 주소 (화면이 아닌 정적 파일·사진·상태 확인)
SKIP_EXPIRE_PREFIXES = ("/static", "/uploads", "/health")


def _expire_overdue_pots() -> None:
    with SessionLocal() as db:
        expire_overdue_pots(db)


@app.middleware("http")
async def expire_overdue_pots_middleware(request: Request, call_next):
    """페이지를 열 때마다 마감이 지났는데 목표 금액을 못 채운 팟을 취소·환불 (별도 스케줄러 없음)"""
    if not request.url.path.startswith(SKIP_EXPIRE_PREFIXES):
        await run_in_threadpool(_expire_overdue_pots)
    return await call_next(request)
app.add_exception_handler(LoginRequired, login_required_handler)
register_error_pages(app)  # 화면 주소 오류는 error.html, /api는 JSON
app.include_router(auth.router)
app.include_router(pots.router)
app.include_router(wallet.router)
app.include_router(me.router)
app.include_router(uploads.router)
app.include_router(api.router)
app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/health", tags=["상태 확인"], summary="서버 상태 확인")
def health():
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def root(user: User | None = Depends(get_current_user)):
    """루트 주소: 로그인했으면 팟 목록, 아니면 로그인 화면으로"""
    return RedirectResponse("/pots" if user else "/login", status_code=303)
