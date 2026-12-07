"""지갑·포인트 충전 화면 라우터 (/wallet)"""
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.csrf import verify_csrf
from app.database import get_db
from app.dependencies import require_login
from app.models import PaymentStatus, User
from app.services import wallet as wallet_service
from app.templating import render

router = APIRouter(prefix="/wallet", tags=["지갑·충전 (화면)"])

HTML = {"content": {"text/html": {}}}


PROCESSING_MESSAGE = "결제 승인을 처리하고 있어요. 잠시 뒤 지갑에서 확인해 주세요"


def _failed_url(order_id: str = "", message: str = "") -> str:
    query = {k: v for k, v in {"order_id": order_id, "message": message}.items() if v}
    return "/wallet/charge/failed" + (f"?{urlencode(query)}" if query else "")


def _charge_page(request: Request, user: User, error: str = "", status_code: int = 200, selected: int = 30000):
    return render(
        request,
        "wallet/charge.html",
        {
            "user": user,
            "amounts": wallet_service.CHARGE_AMOUNTS,
            "selected": selected,
            "toss_client_key": get_settings().toss_client_key,
            "error": error,
        },
        status_code=status_code,
    )


@router.get("", summary="지갑 화면 (잔액·보관 중·거래 원장)", response_class=HTMLResponse)
def wallet_page(
    request: Request,
    type: str = Query("", description="HOLD · SETTLE · REFUND (빈 값은 전체)"),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    type_ = type if type in wallet_service.LEDGER_FILTERS else ""
    return render(
        request,
        "wallet/index.html",
        {
            "user": user,
            "entries": wallet_service.list_entries(db, user, type_),
            "held_total": wallet_service.held_total(db, user),
            "type": type_,
            "active_tab": "wallet",
        },
    )


@router.get("/charge", summary="포인트 충전 화면", response_class=HTMLResponse)
def charge_page(request: Request, user: User = Depends(require_login)):
    return _charge_page(request, user)


@router.post(
    "/charge",
    summary="충전 주문 만들기",
    description="허용 금액(10,000·30,000·50,000·100,000)만 받아 결제 대기(READY) 주문을 만들고 결제창 화면으로 303 이동합니다.",
    response_class=RedirectResponse,
    status_code=303,
    responses={400: {"description": "허용하지 않는 금액이거나 오늘 충전 횟수 초과", **HTML}},
)
def create_charge(
    request: Request,
    amount: int = Form(0),
    _: None = Depends(verify_csrf),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    if not get_settings().toss_client_key:
        return _charge_page(request, user, "결제 설정이 아직 준비되지 않았어요", status_code=400)
    try:
        order = wallet_service.create_order(db, user, amount)
    except wallet_service.InvalidChargeAmount:
        return _charge_page(request, user, "충전 금액을 다시 골라주세요", status_code=400)
    except wallet_service.ChargeLimitExceeded:
        msg = f"충전은 하루 {wallet_service.DAILY_CHARGE_LIMIT}번까지 할 수 있어요"
        return _charge_page(request, user, msg, status_code=400, selected=amount)
    return RedirectResponse(f"/wallet/charge/pay?order_id={order.order_id}", status_code=303)


@router.get("/charge/pay", summary="토스 결제창 화면 (결제위젯)", response_class=HTMLResponse)
def pay_page(
    request: Request,
    order_id: str = Query(...),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        order = wallet_service.get_my_order(db, user, order_id)
    except wallet_service.PaymentOrderNotFound:
        return RedirectResponse("/wallet/charge", status_code=303)
    if order.status == PaymentStatus.DONE.value:
        return RedirectResponse(f"/wallet/charged?order_id={order.order_id}", status_code=303)
    if order.status == PaymentStatus.PROCESSING.value:
        return RedirectResponse(_failed_url(order.order_id, PROCESSING_MESSAGE), status_code=303)
    if order.status != PaymentStatus.READY.value:
        return RedirectResponse(_failed_url(order.order_id), status_code=303)
    base = str(request.base_url).rstrip("/")
    return render(
        request,
        "wallet/pay.html",
        {
            "user": user,
            "order": order,
            "toss_client_key": get_settings().toss_client_key,
            "success_url": f"{base}/wallet/charge/success",
            "fail_url": f"{base}/wallet/charge/fail?{urlencode({'order_id': order.order_id})}",
        },
    )


@router.get(
    "/charge/success",
    summary="토스 결제 성공 콜백 (승인 처리)",
    description="금액을 주문과 대조한 뒤 토스 승인 API를 호출하고, 성공하면 잔액을 늘리고 원장에 CHARGE(+)를 남깁니다. "
    "같은 주문은 한 번만 충전됩니다.",
    response_class=RedirectResponse,
    status_code=303,
)
async def charge_success(
    paymentKey: str = Query(...),
    orderId: str = Query(...),
    amount: int = Query(...),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        order = await wallet_service.confirm_charge(db, user, paymentKey, orderId, amount)
    except wallet_service.PaymentOrderNotFound:
        return RedirectResponse(_failed_url(message="충전 주문을 찾을 수 없어요"), status_code=303)
    except wallet_service.PaymentNotConfirmed as e:
        return RedirectResponse(_failed_url(orderId, str(e)), status_code=303)
    return RedirectResponse(f"/wallet/charged?order_id={order.order_id}", status_code=303)


@router.get(
    "/charge/fail",
    summary="토스 결제 실패 콜백",
    description="결제창에서 취소·실패하면 주문을 FAILED로 바꿉니다. 잔액은 바뀌지 않습니다.",
    response_class=RedirectResponse,
    status_code=303,
)
def charge_fail(
    order_id: str = Query(""),
    orderId: str = Query(""),
    message: str = Query(""),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    oid = orderId or order_id
    order = wallet_service.fail_order(db, user, oid) if oid else None
    return RedirectResponse(_failed_url(order.order_id if order else "", message), status_code=303)


@router.get("/charged", summary="충전 완료 화면", response_class=HTMLResponse)
def charged_page(
    request: Request,
    order_id: str = Query(...),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        order = wallet_service.get_my_order(db, user, order_id)
    except wallet_service.PaymentOrderNotFound:
        return RedirectResponse("/wallet", status_code=303)
    if order.status != PaymentStatus.DONE.value:
        message = PROCESSING_MESSAGE if order.status == PaymentStatus.PROCESSING.value else ""
        return RedirectResponse(_failed_url(order.order_id, message), status_code=303)
    entry = wallet_service.charge_entry(db, user, order)
    balance_before = (entry.balance_after if entry else user.balance) - order.amount
    return render(request, "wallet/charged.html", {"user": user, "order": order, "balance_before": balance_before})


@router.get("/charge/failed", summary="충전 실패 화면", response_class=HTMLResponse)
def failed_page(
    request: Request,
    order_id: str = Query(""),
    message: str = Query(""),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    order = None
    if order_id:
        try:
            order = wallet_service.get_my_order(db, user, order_id)
        except wallet_service.PaymentOrderNotFound:
            order = None
    if order is not None and order.status == PaymentStatus.DONE.value:
        return RedirectResponse(f"/wallet/charged?order_id={order.order_id}", status_code=303)
    return render(
        request,
        "wallet/failed.html",
        {"user": user, "order": order, "message": message[:200] or "결제가 취소됐어요"},
    )
