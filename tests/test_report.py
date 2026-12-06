"""문제 신고(/report) · 신고 해결(/resolve) · 정산 보류 화면(27·28) 테스트"""
from datetime import datetime, timezone

from sqlalchemy import select

from app.models import (
    Comment, OrderItem, Participation, ParticipationStatus, Pot, PotStatus, Report, ReportStatus, User,
)
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)

HOST = "host1234@duksung.ac.kr"
MEMBER = "member12@duksung.ac.kr"
OTHER = "other123@duksung.ac.kr"


def _add_member(client, db, pot, email, nickname, item_total=10000, held=13000):
    signup(client, school_email=email, nickname=nickname)
    member = db.scalar(select(User).where(User.school_email == email))
    member.balance -= held
    part = Participation(
        pot_id=pot.id, user_id=member.id, item_total=item_total, held_amount=held,
        status=ParticipationStatus.ACCEPTED.value,
    )
    db.add(part)
    db.flush()
    db.add(OrderItem(participation_id=part.id, name="마라탕", qty=1, price=item_total))
    db.commit()
    return member, part


def _arrived_pot(client, db):
    """총대 + 참여자 2명(각 주문 10,000원, 13,000P 보관)이 확정된 ARRIVED 팟"""
    signup(client, school_email=HOST, nickname="총대덕새")
    login(client, email=HOST)
    post_form(client, "/pots", _valid_pot_form(title="신고 팟"), token_from="/pots/new")
    pot = db.scalar(select(Pot))
    member, part = _add_member(client, db, pot, MEMBER, "참여덕새")
    other, other_part = _add_member(client, db, pot, OTHER, "다른덕새")
    now = datetime.now(timezone.utc)
    pot.status = PotStatus.ARRIVED.value
    pot.ordered_at = now
    pot.arrived_at = now
    db.commit()
    return pot, part, other_part


def _report(client, pot, reason="수량 다름", detail="사리가 1개 빠졌어요"):
    return post_form(
        client, f"/pots/{pot.id}/report", {"reason": reason, "detail": detail},
        token_from=f"/pots/{pot.id}/report",
    )


def test_report_page_and_validation(client, db):
    pot, *_ = _arrived_pot(client, db)
    login(client, email=MEMBER)

    page = client.get(f"/pots/{pot.id}/report")
    assert page.status_code == 200
    assert "어떤 문제가 있나요?" in page.text
    for r in ("미도착", "수량 다름", "상품 문제", "기타"):
        assert f'value="{r}"' in page.text
    assert "신고하면 26,000P 정산이 보류돼요" in page.text

    # 사유 누락이면 400으로 다시 그림
    res = _report(client, pot, reason="")
    assert res.status_code == 400
    assert "신고 사유를 골라 주세요" in res.text
    db.expire_all()
    assert pot.status == PotStatus.ARRIVED.value


def test_report_puts_pot_on_hold_and_blocks_settlement(client, db):
    pot, part, other_part = _arrived_pot(client, db)
    login(client, email=MEMBER)

    res = _report(client, pot)
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/progress"
    db.expire_all()
    assert pot.status == PotStatus.ON_HOLD.value
    report = db.scalar(select(Report))
    assert (report.reason, report.detail, report.status) == ("수량 다름", "사리가 1개 빠졌어요", ReportStatus.OPEN.value)

    # 27 신고자 화면
    page = client.get(f"/pots/{pot.id}/progress").text
    assert "정산이 보류됐어요" in page
    assert "내 신고 · 수량 다름" in page
    assert "총대가 전액 환불하면 13,000P를 돌려받아요" in page
    assert f'action="/pots/{pot.id}/resolve"' in page
    # 신고자는 해결 전에 따로 수령 확인할 수 없음, 같은 신고를 또 낼 수 없음
    assert post_form(client, f"/pots/{pot.id}/confirm", {}, token_from=f"/pots/{pot.id}/progress").status_code == 400
    assert client.get(f"/pots/{pot.id}/report").status_code == 400

    # 다른 참여자는 보류 중에도 수령 확인 가능, 하지만 정산은 멈춤
    login(client, email=OTHER)
    page = client.get(f"/pots/{pot.id}/progress").text
    assert "다른 참여자가 문제를 신고했어요" in page
    res = post_form(client, f"/pots/{pot.id}/confirm", {}, token_from=f"/pots/{pot.id}/progress")
    assert res.status_code == 303
    db.expire_all()
    assert other_part.status == ParticipationStatus.CONFIRMED.value
    assert pot.status == PotStatus.ON_HOLD.value

    # 28 총대 화면
    login(client, email=HOST)
    page = client.get(f"/pots/{pot.id}/requests").text
    assert "문제 신고가 들어왔어요" in page
    assert "참여덕새 · 수량 다름" in page
    assert "26,000P" in page
    assert f'action="/pots/{pot.id}/refund-all"' in page
    assert f'href="/pots/{pot.id}#comments"' in page


def test_resolve_resumes_and_settles(client, db):
    pot, part, other_part = _arrived_pot(client, db)
    login(client, email=MEMBER)
    _report(client, pot)

    # 총대 답변(댓글)이 신고자 화면에 보임
    host = db.scalar(select(User).where(User.school_email == HOST))
    db.add(Comment(pot_id=pot.id, user_id=host.id, content="확인할게요. 로비로 가져다 드릴게요"))
    other_part.status = ParticipationStatus.CONFIRMED.value
    db.commit()
    page = client.get(f"/pots/{pot.id}/progress").text
    assert "총대덕새 (총대)" in page
    assert "로비로 가져다 드릴게요" in page

    # 신고자가 아니면 403
    login(client, email=OTHER)
    assert post_form(client, f"/pots/{pot.id}/resolve", {}, token_from="/pots/new").status_code == 403

    # 신고자가 해결 확인 → 수령 확인 겸함, 다른 참여자도 이미 확인했으니 바로 정산
    login(client, email=MEMBER)
    res = post_form(client, f"/pots/{pot.id}/resolve", {}, token_from=f"/pots/{pot.id}/progress")
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}/confirmed"
    db.expire_all()
    assert db.scalar(select(Report)).status == ReportStatus.RESOLVED.value
    assert pot.status == PotStatus.SETTLED.value
    assert part.status == ParticipationStatus.SETTLED.value

    # 보류 중이 아니면 400
    assert post_form(client, f"/pots/{pot.id}/resolve", {}, token_from="/pots/new").status_code == 400


def test_resolve_without_all_confirmed_goes_back_to_arrived(client, db):
    pot, part, other_part = _arrived_pot(client, db)
    login(client, email=MEMBER)
    _report(client, pot)
    post_form(client, f"/pots/{pot.id}/resolve", {}, token_from=f"/pots/{pot.id}/progress")
    db.expire_all()
    assert pot.status == PotStatus.ARRIVED.value
    assert part.status == ParticipationStatus.CONFIRMED.value
    assert other_part.status == ParticipationStatus.ACCEPTED.value


def test_report_rules(client, db):
    pot, *_ = _arrived_pot(client, db)

    # 총대는 신고 불가
    login(client, email=HOST)
    assert client.get(f"/pots/{pot.id}/report").status_code == 403

    # 도착 전이면 400, 정산 끝났으면 400
    login(client, email=MEMBER)
    pot.status = PotStatus.ORDERED.value
    db.commit()
    assert client.get(f"/pots/{pot.id}/report").status_code == 400
    pot.status = PotStatus.SETTLED.value
    db.commit()
    res = post_form(client, f"/pots/{pot.id}/report", {"reason": "미도착"}, token_from="/pots/new")
    assert res.status_code == 400


def test_refund_all_closes_reports(client, db):
    pot, part, other_part = _arrived_pot(client, db)
    login(client, email=MEMBER)
    _report(client, pot)

    login(client, email=HOST)
    res = post_form(client, f"/pots/{pot.id}/refund-all", {}, token_from=f"/pots/{pot.id}/requests")
    assert res.status_code == 303
    db.expire_all()
    assert pot.status == PotStatus.CANCELED.value
    assert db.scalar(select(Report)).status == ReportStatus.RESOLVED.value
    assert part.status == ParticipationStatus.REFUNDED.value
