"""시간대 공통 처리"""
from datetime import datetime, timezone


def as_utc(value: datetime) -> datetime:
    """시간대 정보가 없는 값은 UTC로 간주 (SQLite는 저장할 때 시간대 정보를 버림)"""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
