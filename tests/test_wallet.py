"""지갑(/wallet) · 토스 포인트 충전(/wallet/charge/*) 테스트. 토스 승인 API는 가짜 함수로 바꿔 끼움"""
import asyncio
from dataclasses import replace
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import LedgerEntry, LedgerType, Participation, ParticipationStatus, PaymentOrder, Pot, User
from app.routers import wallet as wallet_router
from app.services import wallet as wallet_service
from tests.conftest import VALID, login, post_form, signup
from tests.pot_helpers import _valid_pot_form, ensure_pot_templates  # noqa: F401 (autouse fixture)


@pytest.fixture(autouse=True)
def toss_keys(monkeypatch):
    """.env 값과 상관없이 테스트용 가짜 키 사용"""
    fake = replace(get_settings(), toss_client_key="test_ck_fake", toss_secret_key="test_sk_fake")
    monkeypatch.setattr(wallet_router, "get_settings", lambda: fake)
    monkeypatch.setattr(wallet_service, "get_settings", lambda: fake)


@pytest.fixture
def toss_calls(monkeypatch):
    """토스 승인 API 대신 호출 기록만 남기고 DONE을 돌려줌"""
    calls = []

    async def fake_confirm(payment_key, order_id, amount):
        calls.append((payment_key, order_id, amount))
        return {"status": "DONE", "orderId": order_id, "totalAmount": amount}

    monkeypatch.setattr(wallet_service, "toss_confirm", fake_confirm)
    return calls


def _login(client):
    signup(client)
    login(client)


def _me(db):
    db.expire_all()
    return db.scalar(select(User).where(User.school_email == VALID["school_email"]))


def _create_order(client, amount=30000):
    res = post_form(client, "/wallet/charge", {"amount": str(amount)})
    assert res.status_code == 303, res.text
    assert res.headers["location"].startswith("/wallet/charge/pay?order_id=")
    return res.headers["location"].split("order_id=", 1)[1]


def _success(client, order_id, amount=30000, key="pk_test_1"):
    return client.get(
        "/wallet/charge/success",
        params={"paymentKey": key, "orderId": order_id, "amount": amount},
        follow_redirects=False,
    )


# ---------- 29 지갑 ----------
def test_wallet_requires_login(client):
    res = client.get("/wallet", follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"].startswith("/login")


def test_wallet_page_shows_balance_held_and_ledger(client, db):
    signup(client, school_email="host1234@duksung.ac.kr", nickname="총대덕새")
    login(client, email="host1234@duksung.ac.kr")
    post_form(client, "/pots", _valid_pot_form(title="마라탕 배달팟"), token_from="/pots/new")
    pot = db.scalar(select(Pot))

    _login(client)
    me = _me(db)
    me.balance -= 10000
    db.add(Participation(pot_id=pot.id, user_id=me.id, item_total=8000, held_amount=10000,
                         status=ParticipationStatus.PENDING.value))
    db.add(LedgerEntry(user_id=me.id, type=LedgerType.HOLD.value, pot_id=pot.id, amount=-10000,
                       balance_after=me.balance, created_at=datetime(2026, 12, 1, 3, tzinfo=timezone.utc)))
    db.commit()

    res = client.get("/wallet")
    assert res.status_code == 200
    assert "90,000P" in res.text  # 사용 가능
    assert "팟에 맡긴 포인트&nbsp; 10,000P" in res.text
    assert "마라탕 배달팟 참여" in res.text
    assert "12.01 · 팟에 맡김" in res.text
    assert "-10,000P" in res.text
    assert "가입 축하 포인트" in res.text
    assert "+100,000P" in res.text
    assert 'href="/wallet/charge"' in res.text

    # 필터: 보관만
    res = client.get("/wallet?type=HOLD")
    assert "마라탕 배달팟 참여" in res.text
    assert "가입 축하 포인트" not in res.text
    # 모르는 필터 값은 전체
    res = client.get("/wallet?type=BOGUS")
    assert "가입 축하 포인트" in res.text


# ---------- 30 충전 · 주문 ----------
def test_charge_page_lists_amounts(client, db):
    _login(client)
    res = client.get("/wallet/charge")
    assert res.status_code == 200
    for a in ("10,000P", "30,000P", "50,000P", "100,000P"):
        assert a in res.text
    assert "30,000P 결제하기" in res.text
    assert "토스페이먼츠 테스트 결제예요" in res.text


def test_charge_page_without_key_disables_button(client, monkeypatch):
    no_key = replace(get_settings(), toss_client_key="", toss_secret_key="")
    monkeypatch.setattr(wallet_router, "get_settings", lambda: no_key)
    _login(client)
    res = client.get("/wallet/charge")
    assert "disabled" in res.text
    assert "결제 키가 설정되지 않아" in res.text
    res = post_form(client, "/wallet/charge", {"amount": "30000"})
    assert res.status_code == 400


@pytest.mark.parametrize("amount", ["0", "5000", "30001", "200000", "-10000"])
def test_create_order_rejects_amount_not_in_list(client, db, amount):
    _login(client)
    res = post_form(client, "/wallet/charge", {"amount": amount})
    assert res.status_code == 400
    assert "충전 금액을 다시 골라주세요" in res.text
    assert db.scalar(select(PaymentOrder)) is None


def test_create_order_requires_csrf(client, db):
    _login(client)
    res = client.post("/wallet/charge", data={"amount": "30000"}, follow_redirects=False)
    assert res.status_code in (400, 403)
    assert db.scalar(select(PaymentOrder)) is None


def test_create_order_daily_limit(client, db):
    _login(client)
    for _ in range(wallet_service.DAILY_CHARGE_LIMIT):
        _create_order(client)
    res = post_form(client, "/wallet/charge", {"amount": "30000"})
    assert res.status_code == 400
    assert "하루 5번까지" in res.text


def test_pay_page_renders_widget_data(client, db):
    _login(client)
    order_id = _create_order(client, 50000)
    order = db.scalar(select(PaymentOrder))
    assert order.status == "READY" and order.amount == 50000

    res = client.get(f"/wallet/charge/pay?order_id={order_id}")
    assert res.status_code == 200
    assert 'data-client-key="test_ck_fake"' in res.text
    assert 'data-amount="50000"' in res.text
    assert f'data-order-id="{order_id}"' in res.text
    assert 'data-success-url="http://testserver/wallet/charge/success"' in res.text
    assert "https://js.tosspayments.com/v2/standard" in res.text
    assert "test_sk_fake" not in res.text  # 시크릿 키는 화면에 절대 노출 안 함


def test_pay_page_of_other_users_order_redirects(client, db):
    _login(client)
    order_id = _create_order(client)
    signup(client, school_email="other123@duksung.ac.kr", nickname="남의덕새")
    login(client, email="other123@duksung.ac.kr")
    res = client.get(f"/wallet/charge/pay?order_id={order_id}", follow_redirects=False)
    assert res.headers["location"] == "/wallet/charge"


# ---------- 승인 (successUrl) ----------
def test_success_charges_balance_and_writes_ledger(client, db, toss_calls):
    _login(client)
    order_id = _create_order(client, 30000)

    res = _success(client, order_id)
    assert res.status_code == 303
    assert res.headers["location"] == f"/wallet/charged?order_id={order_id}"
    assert toss_calls == [("pk_test_1", order_id, 30000)]

    me = _me(db)
    assert me.balance == 130000
    order = db.scalar(select(PaymentOrder))
    assert order.status == "DONE" and order.payment_key == "pk_test_1" and order.approved_at
    charge = db.scalar(select(LedgerEntry).where(LedgerEntry.type == LedgerType.CHARGE.value))
    assert charge.amount == 30000  # 충전은 +
    assert charge.balance_after == 130000

    # 32 충전 완료 화면
    res = client.get(f"/wallet/charged?order_id={order_id}")
    assert res.status_code == 200
    assert "충전이 완료됐어요" in res.text
    assert "100,000P" in res.text  # 충전 전 잔액
    assert "130,000P" in res.text  # 충전 후 잔액
    assert "+" not in res.text.split("summary-box", 1)[1].split("</section>", 1)[0]


def test_success_twice_charges_once(client, db, toss_calls):
    _login(client)
    order_id = _create_order(client)
    _success(client, order_id)
    res = _success(client, order_id)  # 새로고침 · 중복 콜백
    assert res.headers["location"] == f"/wallet/charged?order_id={order_id}"
    assert len(toss_calls) == 1
    assert _me(db).balance == 130000
    charges = db.scalars(select(LedgerEntry).where(LedgerEntry.type == LedgerType.CHARGE.value)).all()
    assert len(charges) == 1


def test_success_with_tampered_amount_is_rejected(client, db, toss_calls):
    _login(client)
    order_id = _create_order(client, 10000)
    res = _success(client, order_id, amount=100000)
    assert res.status_code == 303
    assert res.headers["location"].startswith(f"/wallet/charge/failed?order_id={order_id}")
    assert toss_calls == []  # 토스 승인 API를 부르지 않음
    assert _me(db).balance == 100000
    assert db.scalar(select(PaymentOrder)).status == "FAILED"

    # 실패한 주문은 다시 승인 불가
    res = _success(client, order_id, amount=10000)
    assert res.headers["location"].startswith("/wallet/charge/failed")
    assert _me(db).balance == 100000


def test_success_when_toss_rejects_keeps_balance(client, db, monkeypatch):
    async def reject(payment_key, order_id, amount):
        raise wallet_service.TossConfirmError("REJECT_CARD_COMPANY", "카드사에서 결제를 거절했어요")

    monkeypatch.setattr(wallet_service, "toss_confirm", reject)
    _login(client)
    order_id = _create_order(client)
    res = _success(client, order_id)
    assert res.headers["location"].startswith(f"/wallet/charge/failed?order_id={order_id}")
    assert _me(db).balance == 100000
    order = db.scalar(select(PaymentOrder))
    assert order.status == "FAILED"
    assert db.scalar(select(LedgerEntry).where(LedgerEntry.type == LedgerType.CHARGE.value)) is None

    res = client.get(res.headers["location"])
    assert res.status_code == 200
    assert "결제가 완료되지 않았어요" in res.text
    assert "카드사에서 결제를 거절했어요" in res.text
    assert "없음" in res.text


def test_success_for_other_users_order_does_nothing(client, db, toss_calls):
    _login(client)
    order_id = _create_order(client)
    signup(client, school_email="other123@duksung.ac.kr", nickname="남의덕새")
    login(client, email="other123@duksung.ac.kr")
    res = _success(client, order_id)
    assert res.headers["location"].startswith("/wallet/charge/failed")
    assert toss_calls == []
    assert db.scalar(select(PaymentOrder)).status == "READY"


# ---------- 실패 (failUrl) · 33 ----------
def test_fail_callback_marks_failed_and_balance_unchanged(client, db):
    _login(client)
    order_id = _create_order(client)
    res = client.get(
        "/wallet/charge/fail",
        params={"order_id": order_id, "code": "PAY_PROCESS_CANCELED", "message": "사용자가 결제를 취소했어요", "orderId": order_id},
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert res.headers["location"].startswith(f"/wallet/charge/failed?order_id={order_id}")
    assert db.scalar(select(PaymentOrder)).status == "FAILED"
    assert _me(db).balance == 100000

    res = client.get(res.headers["location"])
    assert "사용자가 결제를 취소했어요" in res.text
    assert "30,000원" in res.text
    assert 'href="/wallet/charge"' in res.text


def test_charged_page_for_unpaid_order_redirects_to_failed(client, db):
    _login(client)
    order_id = _create_order(client)
    res = client.get(f"/wallet/charged?order_id={order_id}", follow_redirects=False)
    assert res.headers["location"].startswith("/wallet/charge/failed")


# ---------- 토스 승인 API 호출 ----------
def test_toss_confirm_sends_basic_auth(monkeypatch):
    sent = {}

    class FakeResponse:
        status_code = 200
        content = b"{}"

        def json(self):
            return {"status": "DONE"}

    async def fake_post(self, url, headers, json):
        sent.update(url=url, headers=headers, json=json)
        return FakeResponse()

    monkeypatch.setattr(wallet_service.httpx.AsyncClient, "post", fake_post)
    assert asyncio.run(wallet_service.toss_confirm("pk", "dukpot-abcdef", 30000)) == {"status": "DONE"}
    assert sent["url"] == "https://api.tosspayments.com/v1/payments/confirm"
    assert sent["headers"]["Authorization"] == "Basic dGVzdF9za19mYWtlOg=="  # base64("test_sk_fake:")
    assert sent["json"] == {"paymentKey": "pk", "orderId": "dukpot-abcdef", "amount": 30000}


def test_toss_confirm_error_raises(monkeypatch):
    class FakeResponse:
        status_code = 400
        content = b"{}"

        def json(self):
            return {"code": "INVALID_REQUEST", "message": "잘못된 요청입니다."}

    async def fake_post(*args, **kwargs):
        return FakeResponse()

    monkeypatch.setattr(wallet_service.httpx.AsyncClient, "post", fake_post)
    with pytest.raises(wallet_service.TossConfirmError) as e:
        asyncio.run(wallet_service.toss_confirm("pk", "dukpot-abcdef", 30000))
    assert e.value.code == "INVALID_REQUEST"


def test_network_error_marks_order_failed(client, db, monkeypatch):
    async def timeout(*args, **kwargs):
        raise httpx.ConnectTimeout("timeout")

    _login(client)
    order_id = _create_order(client)
    # TestClient도 httpx를 쓰므로 비동기 클라이언트만 바꿔 끼움
    monkeypatch.setattr(wallet_service.httpx.AsyncClient, "post", timeout)
    res = _success(client, order_id)

    assert res.headers["location"].startswith(f"/wallet/charge/failed?order_id={order_id}")
    assert db.scalar(select(PaymentOrder)).status == "FAILED"
    assert _me(db).balance == 100000
