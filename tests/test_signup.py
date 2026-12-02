import pytest

from app.models import LedgerEntry, LedgerType, User
from tests.conftest import VALID, post_form, signup


def test_signup_success_gives_points_and_ledger(client, db):
    r = signup(client)
    assert r.status_code == 303 and r.headers["location"] == "/login"

    user = db.query(User).one()
    assert user.school_email == VALID["school_email"]
    assert user.balance == 100_000
    assert user.password_hash != VALID["password"]  # 원문 저장 금지
    assert user.password_hash.startswith("$argon2")

    entry = db.query(LedgerEntry).one()  # 가입 지급이 원장에 같이 기록돼야 해요
    assert entry.user_id == user.id
    assert entry.type == LedgerType.SIGNUP
    assert entry.amount == 100_000 and entry.balance_after == 100_000


def test_signup_page_renders(client):
    r = client.get("/signup")
    assert r.status_code == 200
    assert "학교 이메일" in r.text and "가온Ⅰ관" in r.text


def test_email_is_normalized_to_lowercase(client, db):
    signup(client, school_email="  A1234567@Duksung.AC.KR ")
    assert db.query(User).one().school_email == "a1234567@duksung.ac.kr"


def test_duplicate_email_rejected_even_with_different_case(client, db):
    assert signup(client).status_code == 303
    r = signup(client, school_email="A1234567@DUKSUNG.ac.kr")
    assert r.status_code == 400
    assert "이미 가입된 이메일이에요" in r.text
    assert db.query(User).count() == 1
    assert db.query(LedgerEntry).count() == 1  # 실패한 가입은 포인트도 안 줘요


@pytest.mark.parametrize(
    "password, message",
    [
        ("abc12", "8자 이상"),  # 너무 짧음
        ("onlyletters", "영문과 숫자"),  # 숫자 없음
        ("12345678", "영문과 숫자"),  # 영문 없음
        ("password123", "너무 흔한"),  # 흔한 비밀번호
        ("Password1234", "너무 흔한"),  # 대소문자만 바꾼 흔한 비밀번호
        ("x1" * 70, "128자 이하"),  # 너무 김
        ("a1234567zz", "이메일"),  # 이메일 아이디가 포함됨
    ],
)
def test_weak_passwords_rejected(client, db, password, message):
    r = signup(client, password=password, password_confirm=password)
    assert r.status_code == 400
    assert message in r.text
    assert db.query(User).count() == 0


@pytest.mark.parametrize(
    "field, value",
    [
        ("school_email", "not-an-email"),
        ("school_email", "a@b"),
        ("school_email", ""),
        ("nickname", ""),
        ("nickname", "가" * 13),
        ("dorm", "없는기숙사"),
        ("dorm", ""),
    ],
)
def test_invalid_fields_rejected(client, db, field, value):
    r = signup(client, **{field: value})
    assert r.status_code == 400
    assert db.query(User).count() == 0


def test_signup_does_not_echo_password(client):
    r = signup(client, password="abc", password_confirm="abc")
    assert 'value="abc"' not in r.text


def test_password_confirm_mismatch_rejected(client, db):
    r = signup(client, password_confirm="goodpass2")
    assert r.status_code == 400
    assert "비밀번호가 일치하지 않아요" in r.text
    assert db.query(User).count() == 0


def test_password_confirm_missing_rejected(client, db):
    r = signup(client, password_confirm="")
    assert r.status_code == 400
    assert "비밀번호가 일치하지 않아요" in r.text


def test_password_fields_have_eye_toggle(client):
    html = client.get("/signup").text
    assert 'data-toggle-password="password"' in html
    assert 'data-toggle-password="password_confirm"' in html
    assert "실제 돈이 아닌 가상 포인트예요" in html


def test_signup_without_csrf_token_is_forbidden(client, db):
    r = client.post("/signup", data=VALID)
    assert r.status_code == 403
    assert db.query(User).count() == 0


def test_signup_with_forged_csrf_token_is_forbidden(client, db):
    r = client.post("/signup", data={**VALID, "csrf_token": "f" * 64})
    assert r.status_code == 403
    assert db.query(User).count() == 0


def test_csrf_token_from_another_browser_is_rejected(client, db):
    from fastapi.testclient import TestClient

    from app.main import app
    from tests.conftest import csrf_token

    stolen = csrf_token(client, "/signup")
    with TestClient(app) as other:  # 쿠키가 다른 브라우저
        r = other.post("/signup", data={**VALID, "csrf_token": stolen})
    assert r.status_code == 403
    assert db.query(User).count() == 0


def test_signup_is_atomic_when_ledger_write_fails(client, db, monkeypatch):
    """원장 기록이 실패하면 가입도 통째로 취소돼야 해요."""
    from app.services import auth as auth_service

    def boom(*args, **kwargs):
        raise RuntimeError("ledger failure")

    monkeypatch.setattr(auth_service, "LedgerEntry", boom)
    with pytest.raises(RuntimeError):
        post_form(client, "/signup", VALID)
    assert db.query(User).count() == 0
