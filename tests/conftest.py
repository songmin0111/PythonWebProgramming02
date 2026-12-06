"""테스트 공통 설정 (실제 DB 대신 임시 DB 사용)"""
import os
import re
import tempfile

# app import 전에 환경변수 설정 필요 (설정을 import 시점에 읽음)
_tmp = tempfile.mkdtemp()
os.environ["SECRET_KEY"] = "test-secret-key-for-pytest-only-0123456789"
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"

import pytest  # noqa: E402
from fastapi import Depends  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.dependencies import require_login  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402

VALID = {
    "school_email": "a1234567@duksung.ac.kr",
    "password": "goodpass1",
    "password_confirm": "goodpass1",
    "nickname": "솜이",
    "dorm": "가온Ⅰ관",
}


# 로그인 필요 화면을 흉내 내는 테스트용 주소 (실제 /pots는 다른 담당 구현)
@app.get("/_protected")
def _protected(user: User = Depends(require_login)):
    return {"nickname": user.nickname}


@pytest.fixture(autouse=True)
def fresh_db():
    """테스트마다 테이블을 새로 생성 (테스트 간 영향 차단)"""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.close()


def csrf_token(client: TestClient, path: str = "/login") -> str:
    """화면(GET)을 열어 폼의 CSRF 토큰 추출 (쿠키도 함께 저장)"""
    html = client.get(path).text
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def post_form(client: TestClient, path: str, data: dict, token_from: str | None = None, **kw):
    """CSRF 토큰을 붙여 폼 POST"""
    data = {**data, "csrf_token": csrf_token(client, token_from or path)}
    return client.post(path, data=data, follow_redirects=False, **kw)


def signup(client: TestClient, **overrides):
    return post_form(client, "/signup", {**VALID, **overrides})


def login(client: TestClient, email=VALID["school_email"], password=VALID["password"], **extra):
    return post_form(client, "/login", {"school_email": email, "password": password, **extra})
