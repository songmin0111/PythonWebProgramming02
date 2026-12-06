"""팟 목록·검색·필터, 상세 조회, 댓글 테스트"""
from sqlalchemy import select

from app.models import Participation, ParticipationStatus, Pot, User
from tests.conftest import login, post_form, signup
from tests.pot_helpers import _future_deadline, _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)


# ---------- 1. 팟 목록·검색·필터 ----------
def test_pot_list_empty_and_filter(client, db):
    # 비로그인 상태에서도 팟 목록 조회 가능 (빈 화면 안내 확인)
    res = client.get("/pots")
    assert res.status_code == 200
    assert "아직 열린 팟이 없어요" in res.text

    # 회원가입·로그인 후 2개의 팟 생성
    signup(client)
    login(client)

    r1 = post_form(
        client,
        "/pots",
        _valid_pot_form(title="마라탕 팟", category="배달", site_name="요기요", deadline=_future_deadline(5)),
        token_from="/pots/new",
    )
    assert r1.status_code == 303

    r2 = post_form(
        client,
        "/pots",
        _valid_pot_form(title="휴지 공동구매", category="생필품", site_name="쿠팡", deadline=_future_deadline(2)),
        token_from="/pots/new",
    )
    assert r2.status_code == 303

    # 기본 정렬(deadline): 마감 임박순(휴지 공동구매 -> 마라탕 팟)
    res_all = client.get("/pots")
    assert res_all.status_code == 200
    assert res_all.text.index("휴지 공동구매") < res_all.text.index("마라탕 팟")

    # 최신순 정렬(sort=new): 나중에 만든 마라탕 팟이 먼저
    res_new = client.get("/pots?sort=new")
    assert res_new.status_code == 200
    assert res_new.text.index("휴지 공동구매") < res_new.text.index("마라탕 팟")

    # 카테고리 필터
    res_cat = client.get("/pots?category=생필품")
    assert "휴지 공동구매" in res_cat.text
    assert "마라탕 팟" not in res_cat.text

    # 검색어 필터 (구매 사이트명 검색)
    res_q = client.get("/pots?q=요기요")
    assert "마라탕 팟" in res_q.text
    assert "휴지 공동구매" not in res_q.text


# ---------- 4. 팟 상세 조회 (404 및 역할별 분기) ----------
def test_pot_detail_not_found_404(client):
    res = client.get("/pots/99999")
    assert res.status_code == 404


def test_pot_detail_role_branches(client, db):
    # 1) 총대 회원가입·로그인 후 팟 생성
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(title="치킨 같이 시켜요"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    # 총대 본인 조회 -> '신청 관리' 및 '팟 정보 수정' 버튼 노출
    res_host = client.get(f"/pots/{pot.id}")
    assert res_host.status_code == 200
    assert "치킨 같이 시켜요" in res_host.text
    assert "신청 관리" in res_host.text
    assert "팟 정보 수정" in res_host.text

    # 2) 다른 회원(비참여자) 로그인 후 조회 -> '내 주문 입력하고 신청하기' 노출
    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")
    res_guest = client.get(f"/pots/{pot.id}")
    assert res_guest.status_code == 200
    assert "내 주문 입력하고 신청하기" in res_guest.text

    # 3) 해당 회원의 참여 신청(PENDING)이 DB에 있을 때 조회 -> '내 신청 보기' 노출
    member = db.scalar(select(User).where(User.school_email == "member12@duksung.ac.kr"))
    db.add(
        Participation(
            pot_id=pot.id,
            user_id=member.id,
            item_total=10000,
            held_amount=13000,
            status=ParticipationStatus.PENDING.value,
        )
    )
    db.commit()

    res_participant = client.get(f"/pots/{pot.id}")
    assert res_participant.status_code == 200
    assert "내 신청 보기" in res_participant.text


# ---------- 12. 댓글 작성 및 상세 조회 반영 (POST /pots/{pot_id}/comments) ----------
def test_create_comment_requires_login_and_404_for_missing_pot(client, db):
    # 1) 비로그ddocker compose up -d --build인 요청 시 차단 확인 (CSRF 선검증 시 403, 인증 리다이렉트 시 303)
    res_unauth = client.post("/pots/1/comments", data={"content": "안녕하세요"})
    assert res_unauth.status_code in (303, 403)
    if res_unauth.status_code == 303:
        assert "/login" in res_unauth.headers["location"]

    # 2) 존재하지 않는 팟 요청 시 404
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")

    res_404 = post_form(
        client,
        "/pots/99999/comments",
        {"content": "없는 팟 댓글"},
        token_from="/pots/new",
    )
    assert res_404.status_code == 404


def test_create_comment_rejects_empty_or_overlong_content_400(client, db):
    from app.models import Comment

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(title="댓글 검증 팟"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    # 1) 빈 값 / 공백만 있는 입력 -> 400
    res_empty = post_form(
        client,
        f"/pots/{pot.id}/comments",
        {"content": "   "},
        token_from="/pots/new",
    )
    assert res_empty.status_code == 400

    # 2) 300자 초과 입력 -> 400
    res_too_long = post_form(
        client,
        f"/pots/{pot.id}/comments",
        {"content": "가" * 301},
        token_from="/pots/new",
    )
    assert res_too_long.status_code == 400

    assert list(db.scalars(select(Comment).where(Comment.pot_id == pot.id)).all()) == []


def test_create_comment_success_and_shown_on_detail(client, db):
    from app.models import Comment

    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(title="댓글 정상 팟"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    signup(client, school_email="member12@duksung.ac.kr", nickname="참여덕새")
    login(client, email="member12@duksung.ac.kr")

    res = post_form(
        client,
        f"/pots/{pot.id}/comments",
        {"content": "  수령 시간 6시 반 괜찮나요?  "},
        token_from="/pots/new",
    )
    assert res.status_code == 303
    assert res.headers["location"] == f"/pots/{pot.id}"

    comments = list(db.scalars(select(Comment).where(Comment.pot_id == pot.id)).all())
    assert len(comments) == 1
    assert comments[0].content == "수령 시간 6시 반 괜찮나요?"

    detail_res = client.get(f"/pots/{pot.id}")
    assert detail_res.status_code == 200
    assert "수령 시간 6시 반 괜찮나요?" in detail_res.text
