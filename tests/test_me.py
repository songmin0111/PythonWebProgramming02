"""마이 화면(/me) 테스트: 참여 중(34) · 내가 연 팟(35) · 완료 내역(36)"""
import re

from sqlalchemy import select

from app.models import OrderItem, Participation, ParticipationStatus, Pot, PotStatus, User
from tests.conftest import login, post_form, signup
from tests.test_pots import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)

ME = "me123456@duksung.ac.kr"
OTHER = "other123@duksung.ac.kr"


def _pot(client, db, email, nickname, title):
    """email 회원이 연 팟 (총대 몫 신청도 같이 저장됨)"""
    signup(client, school_email=email, nickname=nickname)
    login(client, email=email)
    post_form(client, "/pots", _valid_pot_form(title=title), token_from="/pots/new")
    return db.scalar(select(Pot).where(Pot.title == title))


def _join(db, pot, user, status, held=13000, item_total=10000, fee_share=None):
    part = Participation(
        pot_id=pot.id, user_id=user.id, item_total=item_total, held_amount=held,
        status=status, fee_share=fee_share,
    )
    db.add(part)
    db.flush()
    db.add(OrderItem(participation_id=part.id, name="마라탕", qty=1, price=item_total))
    db.commit()
    return part


def _setup(client, db):
    """다른 사람이 연 팟 5개에 내가 여러 상태로 참여 + 내가 연 팟 2개(하나는 정산 완료)"""
    ordered = _pot(client, db, OTHER, "남의덕새", "마라탕 배달팟")
    waiting = _pot(client, db, OTHER, "남의덕새", "생수 나눔팟")
    settled = _pot(client, db, OTHER, "남의덕새", "세제 소분팟")
    canceled = _pot(client, db, OTHER, "남의덕새", "간식 공구팟")
    rejected = _pot(client, db, OTHER, "남의덕새", "휴지 공구팟")

    signup(client, school_email=ME, nickname="솜이")
    me = db.scalar(select(User).where(User.school_email == ME))
    _join(db, ordered, me, ParticipationStatus.ACCEPTED.value)
    ordered.status = PotStatus.ARRIVED.value
    _join(db, waiting, me, ParticipationStatus.PENDING.value, held=6500)
    _join(db, settled, me, ParticipationStatus.SETTLED.value, fee_share=1500)
    settled.status = PotStatus.SETTLED.value
    _join(db, canceled, me, ParticipationStatus.REFUNDED.value, held=4000)
    canceled.status = PotStatus.CANCELED.value
    _join(db, rejected, me, ParticipationStatus.REJECTED.value, held=3000)
    db.commit()

    login(client, email=ME)
    post_form(client, "/pots", _valid_pot_form(title="내가 연 모집팟"), token_from="/pots/new")
    post_form(client, "/pots", _valid_pot_form(title="내가 연 정산팟"), token_from="/pots/new")
    mine = db.scalar(select(Pot).where(Pot.title == "내가 연 정산팟"))
    other = db.scalar(select(User).where(User.school_email == OTHER))
    _join(db, mine, other, ParticipationStatus.SETTLED.value, item_total=16000, fee_share=2000)
    mine.status = PotStatus.SETTLED.value
    for p in mine.participations:
        if p.user_id == me.id:
            p.status = ParticipationStatus.SETTLED.value
    db.commit()
    return me


def test_me_requires_login(client):
    res = client.get("/me", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"].startswith("/login")


def test_me_joined_tab(client, db):
    _setup(client, db)
    res = client.get("/me")
    assert res.status_code == 200
    text = res.text
    assert "솜이" in text
    assert 'action="/logout"' in text
    assert 'aria-current="page"' in text and 'href="/me"' in text  # 하단 탭 마이
    # 숫자 카드: 참여 중 2, 정산 완료 2(참여 1 + 내가 연 팟 1), 환불 2(취소 환불 + 거절)
    counts = [int(n) for n in re.findall(r'<dd class="[^"]*">(\d+)</dd>', text)]
    assert counts == [2, 2, 2]

    assert "마라탕 배달팟" in text and "수령 확인 필요" in text and "13,000P 보관" in text
    assert "생수 나눔팟" in text and "수락 대기" in text and "6,500P 보관" in text
    assert "/pots/" in text and "/progress" in text
    # 확정/신청 인원 (총대 포함): 도착한 팟은 총대+나 확정 2/2명, 대기 중인 팟은 총대만 확정 1/2명
    assert "2/2명" in text and "1/2명" in text
    # 끝난 팟과 내가 연 팟은 참여 중에 없음
    assert "세제 소분팟" not in text
    assert "간식 공구팟" not in text
    assert "내가 연 모집팟" not in text


def test_me_hosted_tab(client, db):
    _setup(client, db)
    res = client.get("/me?tab=hosted")
    text = res.text
    assert "내가 연 모집팟" in text
    assert "내가 연 정산팟" in text
    assert "+18,000P 받음" in text  # 16,000 + 배송비 분담 2,000
    assert "정산 완료" in text
    assert "마라탕 배달팟" not in text


def test_me_done_tab(client, db):
    _setup(client, db)
    text = client.get("/me?tab=done").text
    assert "세제 소분팟" in text and "11,500P 결제" in text
    assert "간식 공구팟" in text and "4,000P 환불" in text and "취소 · 환불됨" in text
    assert "휴지 공구팟" in text and "거절 · 환불됨" in text
    assert "내가 연 정산팟" in text and "+18,000P 받음" in text
    assert "마라탕 배달팟" not in text
    assert "내가 연 모집팟" not in text


def test_me_unknown_tab_falls_back_to_joined(client, db):
    _setup(client, db)
    text = client.get("/me?tab=bogus").text
    assert "마라탕 배달팟" in text
    assert '<a class="filter-chip-line" href="/me?tab=joined" aria-current="true">' in text


def test_me_does_not_show_other_users_items(client, db):
    _setup(client, db)
    signup(client, school_email="third123@duksung.ac.kr", nickname="새덕새")
    login(client, email="third123@duksung.ac.kr")
    for tab in ("joined", "hosted", "done"):
        text = client.get(f"/me?tab={tab}").text
        assert "마라탕 배달팟" not in text
        assert "내가 연 정산팟" not in text
    assert "참여 중인 팟이 없어요" in client.get("/me").text
    assert "아직 연 팟이 없어요" in client.get("/me?tab=hosted").text
    assert "아직 끝난 팟이 없어요" in client.get("/me?tab=done").text


def test_me_hosted_tab_shows_request_management(client, db):
    _setup(client, db)
    recruiting = db.scalar(select(Pot).where(Pot.title == "내가 연 모집팟"))
    signup(client, school_email="third123@duksung.ac.kr", nickname="새덕새")
    third = db.scalar(select(User).where(User.school_email == "third123@duksung.ac.kr"))
    _join(db, recruiting, third, ParticipationStatus.PENDING.value)
    login(client, email=ME)

    text = client.get("/me?tab=hosted").text
    # 모집 중인 팟에만 신청 관리 줄, 정산 끝난 팟에는 없음
    assert text.count("신청 관리") == 1
    assert "대기 1건" in text
    assert f'href="/pots/{recruiting.id}/requests"' in text
    # 다른 탭에서도 "내가 연 팟" 칩에 대기 신청 수 표시
    assert 'aria-label="수락 대기 신청 1건"' in client.get("/me").text
