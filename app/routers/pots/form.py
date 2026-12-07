"""팟 만들기·수정 화면"""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.csrf import verify_csrf
from app.database import get_db
from app.dependencies import require_login
from app.models import Pot, PotStatus, User
from app.routers.pots.common import (
    TAGS,
    HTML,
    CATEGORIES,
    FIELD_EXAMPLES,
    DESCRIPTION_EXAMPLES,
    _msg,
    _parse_items,
)
from app.schemas.pots import PotCreateForm, PotUpdateForm
from app.services import pots as pot_service
from app.templating import KST, render


router = APIRouter(prefix="/pots", tags=TAGS)


# ---------- 팟 만들기 ----------
# 템플릿 변수 약속에 맞춰 pot=None, amount_locked, description_examples, values["items"] 반영
def _form_page(
    request: Request,
    user: User,
    status: int = 200,
    errors: dict | None = None,
    values: dict | None = None,
    pot: Pot | None = None,
    amount_locked: bool = False,
):
    form_values = dict(values) if values else {}
    if pot is None and not form_values.get("items"):
        form_values["items"] = [{"name": "", "qty": 1, "price": ""}]
    elif pot is not None and "items" not in form_values:
        # 수정 화면은 총대 본인의 기존 메뉴를 미리 채움
        form_values["items"] = [
            {"name": i.name, "qty": i.qty, "price": i.price}
            for p in pot.participations if p.user_id == pot.host_id
            for i in p.items
        ]

    return render(
        request,
        "pots/form.html",
        {
            "user": user,
            "active_tab": "home" if pot else "new",
            "pot": pot,
            "values": form_values,
            "errors": errors or {},
            "categories": CATEGORIES,
            "amount_locked": amount_locked,
            "description_examples": DESCRIPTION_EXAMPLES,
            "field_examples": FIELD_EXAMPLES,
        },
        status_code=status,
    )


@router.get("/new", summary="팟 만들기 화면", response_class=HTMLResponse)
def new_pot_page(request: Request, user: User = Depends(require_login)):
    # 모집 마감 기본값: 지금(KST)부터 2시간 뒤 정각. 빈 칸의 "연도-월-일 --:--" 대신 실제 시각을 보여 줌
    now_kst = datetime.now(KST)
    default_deadline = (now_kst + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
    return _form_page(request, user, values={"deadline": f"{default_deadline:%Y-%m-%dT%H:%M}"})


@router.post(
    "",
    dependencies=[Depends(verify_csrf)],
    summary="팟 만들기 처리",
    description="새 공동구매 팟(RECRUITING)과 총대 본인의 확정 참여(ACCEPTED, 보관 0P)·주문 항목을 한 트랜잭션으로 저장하고 팟 상세 화면으로 이동합니다.",
    response_class=HTMLResponse,
    status_code=303,
    responses={
        303: {"description": "팟 생성 성공 → /pots/{pot_id} 로 이동"},
        400: {**HTML, "description": "입력 오류 (필수값 누락, 금액·마감 시각 오류, 무료배달 기준 오류, 내 주문 누락). 팟 만들기 화면을 오류 문구와 함께 다시 보여 줍니다"},
        403: {"description": "CSRF 토큰이 없거나 틀렸습니다"},
    },
)
def create_pot(
    request: Request,
    title: str = Form("", description="팟 제목 (1~100자)"),
    description: str = Form("", description="멤버에게 전할 말 (필수, 1~200자)"),
    category: str = Form("", description="카테고리: 배달 · 식료품 · 생필품 · 기타"),
    site_name: str = Form("", description="구매 사이트 또는 가게명 (1~50자)"),
    goal_amount: str = Form("", description="목표 금액 (0원 초과)"),
    delivery_fee: str = Form("", description="예상 배송비 (0원 이상)"),
    free_delivery_min: str = Form("", description="무료배달 기준 금액 (선택, 목표 금액 이상)"),
    pickup_place: str = Form("", description="수령 장소 (1~100자)"),
    deadline: str = Form("", description="모집 마감 시각 (현재 이후)"),
    item_name: list[str] = Form([], description="총대 주문 상품명 목록"),
    item_qty: list[str] = Form([], description="총대 주문 수량 목록 (1개 이상)"),
    item_price: list[str] = Form([], description="총대 주문 단가 목록 (100원 이상)"),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    # 반복 입력된 총대 주문 항목 파싱
    raw_items, parsed_items, errors = _parse_items(item_name, item_qty, item_price, default_qty="")

    # raw_items를 values["items"] 안으로 포함
    values = {
        "title": title,
        "description": description,
        "category": category,
        "site_name": site_name,
        "goal_amount": goal_amount,
        "delivery_fee": delivery_fee,
        "free_delivery_min": free_delivery_min,
        "pickup_place": pickup_place,
        "deadline": deadline,
        "items": raw_items,
    }

    # 숫자·날짜 문자열 사전 변환
    try:
        goal_val = int(goal_amount)
    except ValueError:
        errors["goal_amount"] = "목표 금액을 숫자로 입력해 주세요"
        goal_val = 0

    try:
        fee_val = int(delivery_fee)
    except ValueError:
        errors["delivery_fee"] = "배송비를 숫자로 입력해 주세요"
        fee_val = -1

    free_min_val: int | None = None
    if free_delivery_min.strip():
        try:
            free_min_val = int(free_delivery_min)
        except ValueError:
            errors["free_delivery_min"] = "무료배달 기준 금액을 숫자로 입력해 주세요"

    if not deadline.strip():
        errors["deadline"] = "모집 마감 시각을 선택해 주세요"

    if errors:
        return _form_page(request, user, 400, errors, values)

    try:
        data = PotCreateForm(
            title=title,
            description=description,
            category=category,
            site_name=site_name,
            goal_amount=goal_val,
            delivery_fee=fee_val,
            free_delivery_min=free_min_val,
            pickup_place=pickup_place,
            deadline=deadline,  # type: ignore[arg-type]
            items=parsed_items,
        )
    except ValidationError as e:
        # 필드별 오류 (여러 필드에 걸친 model_validator 검사는 loc이 비어 있음)
        for err in e.errors():
            errors[str(err["loc"][0]) if err["loc"] else "free_delivery_min"] = _msg(err)
        return _form_page(request, user, 400, errors, values)

    pot = pot_service.create_pot(db, user, data)
    return RedirectResponse(f"/pots/{pot.id}", status_code=303)


# ---------- 팟 정보 수정 ----------
@router.get("/{pot_id}/edit", summary="팟 수정 화면", response_class=HTMLResponse)
def edit_pot_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot, is_host, _, _ = pot_service.get_pot_detail(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")

    if not is_host:
        raise HTTPException(status_code=403, detail="총대만 팟을 수정할 수 있어요")
    if pot.status != PotStatus.RECRUITING.value:
        raise HTTPException(status_code=400, detail=pot_service.EDIT_ONLY_RECRUITING)

    amount_locked = pot_service.has_other_applicants(pot)
    return _form_page(request, user, pot=pot, amount_locked=amount_locked)


@router.post(
    "/{pot_id}/edit",
    dependencies=[Depends(verify_csrf)],
    summary="팟 수정 처리",
    response_class=HTMLResponse,
    status_code=303,
)
def edit_pot(
    pot_id: int,
    request: Request,
    title: str = Form(""),
    description: str = Form(""),
    category: str = Form(""),
    site_name: str = Form(""),
    goal_amount: str = Form(""),
    delivery_fee: str = Form(""),
    free_delivery_min: str = Form(""),
    pickup_place: str = Form(""),
    deadline: str = Form(""),
    item_name: list[str] = Form([], description="총대 주문 상품명 목록"),
    item_qty: list[str] = Form([], description="총대 주문 수량 목록 (1개 이상)"),
    item_price: list[str] = Form([], description="총대 주문 단가 목록 (100원 이상)"),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot, is_host, _, _ = pot_service.get_pot_detail(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")

    if not is_host:
        raise HTTPException(status_code=403, detail="총대만 팟을 수정할 수 있어요")
    if pot.status != PotStatus.RECRUITING.value:
        raise HTTPException(status_code=400, detail=pot_service.EDIT_ONLY_RECRUITING)

    amount_locked = pot_service.has_other_applicants(pot)
    errors: dict[str, str] = {}

    if amount_locked:
        goal_val = pot.goal_amount
        fee_val = pot.delivery_fee
        free_min_val = pot.free_delivery_min
    else:
        try:
            goal_val = int(goal_amount)
        except ValueError:
            errors["goal_amount"] = "목표 금액을 숫자로 입력해 주세요"
            goal_val = 0

        try:
            fee_val = int(delivery_fee)
        except ValueError:
            errors["delivery_fee"] = "배송비를 숫자로 입력해 주세요"
            fee_val = -1

        free_min_val = None
        if free_delivery_min.strip():
            try:
                free_min_val = int(free_delivery_min)
            except ValueError:
                errors["free_delivery_min"] = "무료배달 기준 금액을 숫자로 입력해 주세요"

    values = {
        "title": title,
        "description": description,
        "category": category,
        "site_name": site_name,
        "goal_amount": str(pot.goal_amount) if amount_locked else goal_amount,
        "delivery_fee": str(pot.delivery_fee) if amount_locked else delivery_fee,
        "free_delivery_min": (
            str(pot.free_delivery_min or "") if amount_locked else free_delivery_min
        ),
        "pickup_place": pickup_place,
        "deadline": deadline,
    }

    # 메뉴 칸이 아예 없는 요청은 기존 메뉴 유지. 이름·금액을 모두 비운 줄은 삭제로 처리
    items = None
    if item_name or item_price:
        qtys = list(item_qty)
        for i in range(len(qtys)):
            name = item_name[i] if i < len(item_name) else ""
            price = item_price[i] if i < len(item_price) else ""
            if not name.strip() and not price.strip():
                qtys[i] = ""
        values["items"], items, item_errors = _parse_items(item_name, qtys, item_price)
        errors.update(item_errors)

    if not deadline.strip():
        errors["deadline"] = "모집 마감 시각을 선택해 주세요"

    if errors:
        return _form_page(request, user, 400, errors, values, pot=pot, amount_locked=amount_locked)

    try:
        data = PotUpdateForm(
            title=title,
            description=description,
            category=category,
            site_name=site_name,
            goal_amount=goal_val,
            delivery_fee=fee_val,
            free_delivery_min=free_min_val,
            pickup_place=pickup_place,
            deadline=deadline,  # type: ignore[arg-type]
            items=items,
        )
    except ValidationError as e:
        for err in e.errors():
            errors[str(err["loc"][0]) if err["loc"] else "free_delivery_min"] = _msg(err)
        return _form_page(request, user, 400, errors, values, pot=pot, amount_locked=amount_locked)

    try:
        pot_service.update_pot(db, pot, user, data)
    except pot_service.InvalidPotState as e:
        raise HTTPException(status_code=400, detail=str(e))
    return RedirectResponse(f"/pots/{pot.id}", status_code=303)
