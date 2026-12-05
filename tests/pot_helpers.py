"""팟 테스트 공용 도우미: 임시 템플릿(autouse 픽스처), 마감 시각, 팟 만들기 폼 값"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "app" / "templates"


@pytest.fixture(autouse=True)
def ensure_pot_templates():
    """프론트엔드 담당자가 아직 pots/list.html, pots/form.html을 올리기 전이라도
    백엔드 라우터·변수 전달 테스트가 동작하도록 최소 HTML을 임시 생성하고 테스트 후 정리합니다."""
    created: list[Path] = []
    pots_dir = TEMPLATES_DIR / "pots"
    pots_dir.mkdir(parents=True, exist_ok=True)

    placeholders = {
        pots_dir / "list.html": (
            "<html><body>"
            "{% for p in pots %}<div class='pot'>{{ p.title }}|{{ p.accepted_total }}|{{ p.progress_percent }}%</div>{% endfor %}"
            "{% if not pots %}<p>아직 등록된 공동구매 팟이 없어요.</p>{% endif %}"
            "</body></html>"
        ),
        pots_dir / "form.html": (
            "<html><body>"
            "<form method='post' action='/pots'>"
            "<input type='hidden' name='csrf_token' value='{{ csrf_token }}'>"
            "{% for k, v in errors.items() %}<p class='error'>{{ k }}: {{ v }}</p>{% endfor %}"
            "</form></body></html>"
        ),
        pots_dir / "detail.html": (
            "<html><body>"
            "<h1>{{ pot.title }}</h1>"
            "{% if can_join %}<a href='/pots/{{ pot.id }}/join'>내 주문 입력하고 신청하기</a>"
            "{% elif is_host %}<a href='/pots/{{ pot.id }}/requests'>신청 관리</a>"
            "{% elif my_participation %}<a href='/pots/{{ pot.id }}/joined'>내 신청 보기</a>"
            "{% else %}<span>신청할 수 없어요</span>{% endif %}"
            "</body></html>"
        ),
    }

    for path, content in placeholders.items():
        if not path.exists():
            path.write_text(content, encoding="utf-8")
            created.append(path)

    yield

    for path in created:
        if path.exists():
            path.unlink()


def _future_deadline(hours: int = 3) -> str:
    # 화면 입력처럼 한국 시간(KST) 기준 문자열
    dt = datetime.now(timezone(timedelta(hours=9))) + timedelta(hours=hours)
    return dt.strftime("%Y-%m-%dT%H:%M")


def _valid_pot_form(**overrides) -> dict:
    base = {
        "title": "엽기떡볶이 같이 시켜요",
        "description": "가온1관 로비에서 같이 받아요!",
        "category": "배달",
        "site_name": "배달의민족",
        "goal_amount": "20000",
        "delivery_fee": "3000",
        "free_delivery_min": "30000",
        "pickup_place": "가온1관 1층 로비",
        "deadline": _future_deadline(3),
        "item_name": ["엽기떡볶이 착한맛"],
        "item_qty": ["1"],
        "item_price": ["14000"],
    }
    base.update(overrides)
    return base
