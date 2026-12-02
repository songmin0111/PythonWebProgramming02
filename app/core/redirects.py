"""로그인 후 돌아갈 주소(next) 검사. 우리 사이트 안의 경로만 허용해요."""
from urllib.parse import urlparse


def safe_next(value: str | None, default: str = "/pots") -> str:
    """오픈 리다이렉트 방지: `https://evil.com`, `//evil.com`, `/\\evil.com` 같은 값은 기본 경로로 바꿔요."""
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
