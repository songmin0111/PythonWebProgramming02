from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import models  # noqa: F401  (모델을 불러와야 Base가 표를 알아요)
from app.database import Base, engine
from app.dependencies import LoginRequired, login_required_handler
from app.routers import auth


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)  # 서버가 켜질 때 표가 없으면 만들어요
    yield


app = FastAPI(title="덕팟", lifespan=lifespan)
app.add_exception_handler(LoginRequired, login_required_handler)
app.include_router(auth.router)
app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/health")
def health():
    return {"status": "ok"}
