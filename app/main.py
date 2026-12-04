from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import models  # noqa: F401  (모델을 불러와야 Base가 표를 알아요)
from app.database import Base, engine
from app.dependencies import LoginRequired, login_required_handler
from app.routers import api, auth, me, pots, uploads, wallet


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)  # 서버가 켜질 때 표가 없으면 만들어요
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
app.add_exception_handler(LoginRequired, login_required_handler)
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

