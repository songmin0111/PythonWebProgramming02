"""로그인 후 이동 주소(next) 검사 (사이트 내부 경로만 허용)"""
from urllib.parse import urlparse


def safe_next(value: str | None, default: str = "/pots") -> str:
    """오픈 리다이렉트 방지: `https://evil.com`, `//evil.com`, `/\\evil.com` 등은 기본 경로로 대체"""
    if not value or len(value) > 200:
        return default
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return default
    if any(ord(c) < 32 for c in value):  # 줄바꿈 등 제어 문자 차단
        return default
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc:
        return default
    return value
