"""설정은 환경변수에서만 읽기 (코드에 비밀 값 금지)"""
import os
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()  # .env가 있으면 환경변수로 로드 (없어도 무방)

_PLACEHOLDER_KEYS = {"", "change-me"}


@dataclass(frozen=True)
class Settings:
    secret_key: str
    database_url: str
    cookie_secure: bool  # HTTPS에서만 쿠키를 보낼지 (배포 시 True)


@lru_cache
def get_settings() -> Settings:
    secret_key = os.environ.get("SECRET_KEY", "")
    if secret_key in _PLACEHOLDER_KEYS or len(secret_key) < 16:
        # 비밀 키가 없거나 예시 값이면 서버 시작 차단
        raise RuntimeError("SECRET_KEY 환경변수를 16자 이상의 긴 랜덤 문자열로 설정해 주세요.")
    return Settings(
        secret_key=secret_key,
        database_url=os.environ.get("DATABASE_URL", "sqlite:///./dukpot.db"),
        cookie_secure=os.environ.get("COOKIE_SECURE", "false").lower() == "true",
    )
