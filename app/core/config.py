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
    toss_client_key: str  # 토스페이먼츠 테스트 클라이언트 키 (결제창 SDK용, 화면에 노출돼도 됨)
    toss_secret_key: str  # 토스페이먼츠 테스트 시크릿 키 (승인 API용, 서버에서만 사용)
    upload_dir: str  # 참여 신청 사진 저장 폴더 (Docker에서는 /data 볼륨 아래)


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
        # 키가 없으면 충전 화면에서 결제 버튼을 막고 안내만 보여 줌
        toss_client_key=os.environ.get("TOSS_CLIENT_KEY", ""),
        toss_secret_key=os.environ.get("TOSS_SECRET_KEY", ""),
        upload_dir=os.environ.get("UPLOAD_DIR", "uploads"),
    )
