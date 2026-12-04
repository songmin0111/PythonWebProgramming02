"""홈 카드 마감 문구(deadline_text) 테스트"""
from datetime import datetime, timedelta, timezone

from app.templating import KST, deadline_text


def _after(**kw):
    return datetime.now(timezone.utc) + timedelta(**kw)


def test_deadline_text_minutes_and_hours():
    assert deadline_text(_after(minutes=-1)) == "마감됨"
    assert deadline_text(_after(minutes=32, seconds=30)) == "마감 32분 전"
    assert deadline_text(_after(hours=6, minutes=50)) == "마감 6시간 전"
    assert deadline_text(_after(hours=23, minutes=59)) == "마감 23시간 전"


def test_deadline_text_after_24_hours_uses_date():
    deadline = _after(hours=24, minutes=30)
    days = (deadline.astimezone(KST).date() - datetime.now(KST).date()).days
    local = deadline.astimezone(KST)
    expected = "내일 마감" if days == 1 else f"{local.month}/{local.day} 마감"
    assert deadline_text(deadline) == expected
    local = _after(days=5).astimezone(KST)
    assert deadline_text(_after(days=5)) == f"{local.month}/{local.day} 마감"
