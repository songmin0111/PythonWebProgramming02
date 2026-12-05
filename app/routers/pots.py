"""공동구매 팟 화면·폼 라우터 (/pots)"""
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.csrf import verify_csrf
from app.database import get_db
from app.dependencies import get_current_user, require_login
from app.models import Pot, PotCategory, PotStatus, User, ParticipationStatus
from app.schemas.pots import (
    REPORT_REASONS,
    OrderItemInput,
    ParticipationCreateForm,
    ParticipationUpdateForm,
    PotCreateForm,
    PotUpdateForm,
    ReportForm,
)
from app.services import pots as pot_service
from app.templating import KST, render

router = APIRouter(prefix="/pots", tags=["공동구매 팟 (화면)"])

HTML = {"content": {"text/html": {}}}
CATEGORIES = [c.value for c in PotCategory]
# 팟 만들기 칸별 예시 문구 (카테고리 -> 칸 이름 -> 예시). 카테고리를 바꾸면 app.js가 placeholder를 교체
FIELD_EXAMPLES = {
    "배달": {
        "title": "예: 마라탕 같이 시켜요",
        "site_name": "예: 배달의민족 · 라화쿵부",
        "description": "예: 마라탕 같이 시켜서 배달비 나눠요. 픽업 시간 맞춰주세요!",
        "pickup_place": "예: 가온1관 1층 로비",
        "item_name": "예: 마라탕 2단계",
    },
    "식료품": {
        "title": "예: 생수 2L 24병 나눠 사요",
        "site_name": "예: 쿠팡",
        # 물건을 나눠 사는 경우: 총대가 나눔 단위와 1인 몫 금액을 적고, 참여자는 그 몫을 신청
        "description": "예: 24병 12,000원 → 6병씩 3,000원으로 나눠요.",
        "pickup_place": "예: 가온2관 택배 보관함 앞",
        "item_name": "예: 생수 2L 6병",
    },
    "생필품": {
        "title": "예: 다이소 휴지 나눠 사요",
        "site_name": "예: 다이소몰",
        "description": "예: 다이소에서 묶음 상품 사서 1개씩 나눠요.",
        "pickup_place": "예: 국제기숙사 1층 라운지",
        "item_name": "예: 3겹 휴지 30롤",
    },
    "기타": {
        "title": "예: 같이 살 물건을 적어주세요",
        "site_name": "예: 쿠팡",
        "description": "예: 함께 구매할 물품과 수령 시간을 적어주세요.",
        "pickup_place": "예: 가온1관 1층 로비",
        "item_name": "예: 상품 이름",
    },
}
# 템플릿 변수 약속(description_examples: 카테고리 -> 멤버에게 전할 말 예시 문구)
DESCRIPTION_EXAMPLES = {c: ex["description"] for c, ex in FIELD_EXAMPLES.items()}

DEFAULT_REJECT_REASONS = [
    "메뉴 품절",
    "금액·수량 불일치",
    "수령 시간·장소 안 맞음",
    "기타",
]

def _msg(err: dict) -> str:
    return err["msg"].removeprefix("Value error, ")


# ---------- 팟 목록 · 검색 ----------
@router.get("", summary="팟 목록·검색 화면", response_class=HTMLResponse)
def pot_list(
    request: Request,
    q: str = Query("", description="검색어 (제목, 구매 사이트, 전할 말)"),
    category: str = Query("", description="카테고리 필터 (배달 · 식료품 · 생필품 · 기타)"),
    sort: str = Query("deadline", description="정렬 기준 (deadline: 마감 임박순, new: 최신순)"),
    user: User | None = Depends(get_current_user),  # 공통 규칙(모든 화면에 user 전달)
    db: Session = Depends(get_db),
):
    normalized_sort = sort if sort in {"deadline", "new"} else "deadline"  # 허용 정렬값 보정
    pots = pot_service.list_pots(db, q=q, category=category, sort=normalized_sort)
    my_pot_ids = pot_service.get_my_pot_ids(db, user)  # 내가 신청한 팟 ID 집합
    return render(
        request,
        "pots/list.html",
        {
            "user": user,  # 공통 변수
            "active_tab": "home",  # 공통 변수 (하단 탭 활성화)
            "pots": pots,
            "q": q,
            "category": category,
            "sort": normalized_sort,
            "categories": CATEGORIES,
            "my_pot_ids": my_pot_ids,   # "참여 중" 배지 표시용
        },
    )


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
    raw_items: list[dict] = []
    parsed_items: list[OrderItemInput] = []
    errors: dict[str, str] = {}

    row_count = max(len(item_name), len(item_qty), len(item_price))
    for i in range(row_count):
        n = item_name[i] if i < len(item_name) else ""
        q_str = item_qty[i] if i < len(item_qty) else ""
        p_str = item_price[i] if i < len(item_price) else ""

        if not n.strip() and not q_str.strip() and not p_str.strip():
            continue

        raw_items.append({"name": n, "qty": q_str, "price": p_str})
        try:
            parsed_items.append(OrderItemInput(name=n, qty=int(q_str), price=int(p_str)))
        except ValidationError as e:
            errors["items"] = _msg(e.errors()[0])
        except ValueError:
            errors["items"] = "주문 항목의 수량과 단가는 숫자로 입력해 주세요"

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

# 총대 입장 신청 관리 · 수락 · 거절 라우터
@router.get("/{pot_id}/requests", summary="총대 신청 관리 화면", response_class=HTMLResponse)
def pot_requests_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot = pot_service.get_pot_applications_for_host(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotPotHost:
        raise HTTPException(status_code=403, detail="총대만 참여 신청을 관리할 수 있어요")

    if pot.status == PotStatus.SETTLED.value:
        return RedirectResponse(f"/pots/{pot_id}/settled", status_code=303)
    if pot.status == PotStatus.CANCELED.value:
        return RedirectResponse(f"/pots/{pot_id}/canceled", status_code=303)

    can_order = pot.accepted_total >= pot.goal_amount

    return render(
        request,
        "pots/manage.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "participations": pot.participations,
            "can_order": can_order,
            # 28 정산 보류: 처리 중인 첫 신고 (없으면 None)
            "report": next(iter(pot.open_reports), None),
        },
    )


@router.get(
    "/{pot_id}/requests/{participation_id}",
    summary="총대 신청 상세 확인 화면",
    response_class=HTMLResponse,
)
def pot_request_detail_page(
    pot_id: int,
    participation_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot = pot_service.get_pot_applications_for_host(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotPotHost:
        raise HTTPException(status_code=403, detail="총대만 참여 신청을 확인할 수 있어요")

    participation = next((p for p in pot.participations if p.id == participation_id), None)
    if participation is None:
        raise HTTPException(status_code=404, detail="존재하지 않는 참여 신청이에요")

    accepted_statuses = {"ACCEPTED", "CONFIRMED", "SETTLED"}
    accepted_ids = {p.id for p in pot.participations if p.status in accepted_statuses}
    total_if_accepted = pot.accepted_total + (
        0 if participation.id in accepted_ids else participation.item_total
        )

    return render(
        request,
        "pots/request.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "participation": participation,
            "reject_reasons": DEFAULT_REJECT_REASONS,
            "total_if_accepted": total_if_accepted,
        },
    )


@router.post(
    "/{pot_id}/requests/{participation_id}/accept",
    dependencies=[Depends(verify_csrf)],
    summary="참여 신청 수락",
    response_class=HTMLResponse,
    status_code=303,
)
def accept_pot_request(
    pot_id: int,
    participation_id: int,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot_service.accept_participation(db, pot_id, participation_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotPotHost:
        raise HTTPException(status_code=403, detail="총대만 참여 신청을 수락할 수 있어요")
    except pot_service.ParticipationNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 참여 신청이에요")
    except pot_service.InvalidParticipationState as e:
        raise HTTPException(status_code=400, detail=str(e) or "수락할 수 없는 신청 상태예요")

    return RedirectResponse(f"/pots/{pot_id}/requests", status_code=303)


@router.post(
    "/{pot_id}/requests/{participation_id}/reject",
    dependencies=[Depends(verify_csrf)],
    summary="참여 신청 거절 및 보류 포인트 환불",
    response_class=HTMLResponse,
    status_code=303,
)
def reject_pot_request(
    pot_id: int,
    participation_id: int,
    reason: str = Form(""),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot_service.reject_participation(db, pot_id, participation_id, user, reason=reason)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotPotHost:
        raise HTTPException(status_code=403, detail="총대만 참여 신청을 거절할 수 있어요")
    except pot_service.ParticipationNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 참여 신청이에요")
    except pot_service.InvalidParticipationState as e:
        raise HTTPException(status_code=400, detail=str(e) or "거절할 수 없는 신청 상태예요")

    return RedirectResponse(f"/pots/{pot_id}/requests", status_code=303)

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

# ---------- 주문 완료 ----------
@router.post(
    "/{pot_id}/order",
    dependencies=[Depends(verify_csrf)],
    summary="주문 완료 (남은 대기 신청은 환불)",
    response_class=HTMLResponse,
    status_code=303,
)
def order_pot_action(
    pot_id: int,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot_service.order_pot(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotPotHost:
        raise HTTPException(status_code=403, detail="총대만 주문 완료할 수 있어요")
    except pot_service.InvalidPotState as e:
        raise HTTPException(status_code=400, detail=str(e) or "주문 완료할 수 없는 상태예요")

    return RedirectResponse(f"/pots/{pot_id}/requests", status_code=303)

# ---------- 팟 도착 알리기 ----------
@router.post(
    "/{pot_id}/arrive",
    dependencies=[Depends(verify_csrf)],
    summary="팟 도착 알리기",
    response_class=HTMLResponse,
    status_code=303,
)
def arrive_pot_action(
    pot_id: int,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot_service.arrive_pot(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotPotHost:
        raise HTTPException(status_code=403, detail="총대만 도착 알림을 보낼 수 있어요")
    except pot_service.InvalidPotState as e:
        raise HTTPException(status_code=400, detail=str(e) or "주문 완료 상태인 팟만 도착 알림을 보낼 수 있어요")

    return RedirectResponse(f"/pots/{pot_id}/requests", status_code=303)

# ---------- 참여자 신청 수정 · 취소 ----------
def _get_my_pending_participation(
    db: Session,
    pot_id: int,
    user: User,
):
    pot, _, my_participation, _ = pot_service.get_pot_detail(db, pot_id, user)
    if my_participation is None:
        raise pot_service.ParticipationNotFound
    if my_participation.status != ParticipationStatus.PENDING.value:
        raise pot_service.InvalidParticipationState("총대가 수락했거나 이미 처리된 신청이에요")
    return pot, my_participation


def _render_join_edit_page(
    request: Request,
    user: User,
    pot: Pot,
    participation,
    status: int = 200,
    errors: dict[str, str] | None = None,
    values: dict | None = None,
    shortage: int = 0,
):
    form_values = (
        dict(values)
        if values
        else {
            "items": [
                {"name": item.name, "qty": item.qty, "price": item.price}
                for item in participation.items
            ],
            "request_note": participation.request_note or "",
            "link": participation.link or "",
        }
    )
    return render(
        request,
        "pots/join.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "participation": participation,
            "editing": True,
            "shortage": shortage,
            "values": form_values,
            "errors": errors or {},
        },
        status_code=status,
    )


@router.get("/{pot_id}/join/edit", summary="참여 신청 수정 화면", response_class=HTMLResponse)
def edit_join_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot, participation = _get_my_pending_participation(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.ParticipationNotFound:
        raise HTTPException(status_code=404, detail="수정할 참여 신청이 없어요")
    except pot_service.InvalidParticipationState as e:
        raise HTTPException(status_code=400, detail=str(e))

    return _render_join_edit_page(request, user, pot, participation)


@router.post(
    "/{pot_id}/join/edit",
    dependencies=[Depends(verify_csrf)],
    summary="참여 신청 수정 처리",
    response_class=HTMLResponse,
    status_code=303,
)
def edit_join(
    pot_id: int,
    request: Request,
    request_note: str = Form(""),
    link: str = Form(""),
    item_name: list[str] = Form([], description="주문 상품명 목록"),
    item_qty: list[str] = Form([], description="주문 수량 목록 (1개 이상)"),
    item_price: list[str] = Form([], description="주문 단가 목록 (100원 이상)"),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot, participation = _get_my_pending_participation(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.ParticipationNotFound:
        raise HTTPException(status_code=404, detail="수정할 참여 신청이 없어요")
    except pot_service.InvalidParticipationState as e:
        raise HTTPException(status_code=400, detail=str(e))

    raw_items: list[dict] = []
    parsed_items: list[OrderItemInput] = []
    errors: dict[str, str] = {}

    row_count = max(len(item_name), len(item_qty), len(item_price))
    for i in range(row_count):
        n = item_name[i] if i < len(item_name) else ""
        q_str = item_qty[i] if i < len(item_qty) else "1"
        p_str = item_price[i] if i < len(item_price) else ""

        if not n.strip() and not q_str.strip() and not p_str.strip():
            continue

        raw_items.append({"name": n, "qty": q_str, "price": p_str})
        try:
            parsed_items.append(OrderItemInput(name=n, qty=int(q_str), price=int(p_str)))
        except ValidationError as e:
            errors["items"] = _msg(e.errors()[0])
        except ValueError:
            errors["items"] = "주문 항목의 수량과 단가는 숫자로 입력해 주세요"

    values = {
        "items": raw_items,
        "request_note": request_note,
        "link": link,
    }

    if errors:
        return _render_join_edit_page(
            request, user, pot, participation, status=400, errors=errors, values=values
        )

    try:
        data = ParticipationUpdateForm(
            items=parsed_items,
            request_note=request_note,
            link=link,
        )
    except ValidationError as e:
        for err in e.errors():
            errors[str(err["loc"][0]) if err["loc"] else "items"] = _msg(err)
        return _render_join_edit_page(
            request, user, pot, participation, status=400, errors=errors, values=values
        )

    try:
        pot_service.update_participation(db, pot_id, participation.id, user, data)
    except pot_service.InvalidParticipationState as e:
        raise HTTPException(status_code=400, detail=str(e) or "수락 대기 중인 신청만 수정할 수 있어요")
    except ValueError as e:
        new_item_total = sum(item.qty * item.price for item in data.items)
        extra_held = max(0, participation.held_amount - participation.item_total)
        new_held_amount = new_item_total + extra_held
        needed_extra = max(0, new_held_amount - participation.held_amount)
        shortage = max(0, needed_extra - user.balance)
        return _render_join_edit_page(
            request,
            user,
            pot,
            participation,
            status=400,
            errors={"balance": str(e)},
            values=values,
            shortage=shortage,
        )

    return RedirectResponse(f"/pots/{pot_id}/joined", status_code=303)


@router.get("/{pot_id}/leave", summary="참여 신청 취소 확인 화면", response_class=HTMLResponse)
def leave_pot_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot, participation = _get_my_pending_participation(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.ParticipationNotFound:
        raise HTTPException(status_code=404, detail="취소할 참여 신청이 없어요")
    except pot_service.InvalidParticipationState as e:
        raise HTTPException(status_code=400, detail=str(e))

    return render(
        request,
        "pots/leave.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "participation": participation,
        },
    )


@router.post(
    "/{pot_id}/leave",
    dependencies=[Depends(verify_csrf)],
    summary="참여 신청 취소 및 보관 포인트 환불",
    response_class=HTMLResponse,
    status_code=303,
)
def leave_pot(
    pot_id: int,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        _, participation = _get_my_pending_participation(db, pot_id, user)
        pot_service.cancel_participation(db, pot_id, participation.id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.ParticipationNotFound:
        raise HTTPException(status_code=404, detail="취소할 참여 신청이 없어요")
    except pot_service.InvalidParticipationState as e:
        raise HTTPException(status_code=400, detail=str(e))

    return RedirectResponse(f"/pots/{pot_id}/canceled", status_code=303)
    
# ---------- 참여 신청 제출 ----------
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
PHOTO_MAX_BYTES = 5 * 1024 * 1024  # 5MB


class InvalidPhoto(Exception):
    """올릴 수 없는 사진 (확장자, 크기, 이미지 아님)"""


def upload_dir() -> Path:
    """참여 신청 사진 폴더. Docker에서는 UPLOAD_DIR=/data/uploads (appuser가 쓸 수 있는 볼륨)"""
    return Path(get_settings().upload_dir) / "participations"


def _is_image(head: bytes) -> bool:
    """파일 앞부분(매직 넘버)으로 실제 이미지인지 확인 (확장자만 바꾼 파일 차단)"""
    return (
        head.startswith(bytes.fromhex("ffd8ff"))  # JPEG
        or head.startswith(bytes.fromhex("89504e470d0a1a0a"))  # PNG
        or head[:6] in (b"GIF87a", b"GIF89a")  # GIF
        or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")  # WEBP
    )


def _save_join_photo(photo: UploadFile | None) -> str | None:
    """사진을 검사해 저장하고 화면용 주소(/uploads/participations/파일명)를 돌려줌. 사진이 없으면 None"""
    if photo is None or not photo.filename:
        return None
    ext = Path(photo.filename).suffix.lower()
    if ext not in PHOTO_EXTS:
        raise InvalidPhoto("사진은 jpg, png, gif, webp 파일만 올릴 수 있어요")
    data = photo.file.read(PHOTO_MAX_BYTES + 1)
    if len(data) > PHOTO_MAX_BYTES:
        raise InvalidPhoto("사진은 5MB 이하로 올려 주세요")
    if not _is_image(data[:12]):
        raise InvalidPhoto("이미지 파일만 올릴 수 있어요")
    folder = upload_dir()
    folder.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}{ext}"
    (folder / filename).write_bytes(data)
    return f"/uploads/participations/{filename}"


def _delete_join_photo(image_path: str | None) -> None:
    """신청이 실패하면 방금 저장한 사진을 지움"""
    if image_path:
        (upload_dir() / Path(image_path).name).unlink(missing_ok=True)


def _render_join_page(
    request: Request,
    user: User,
    pot: Pot,
    status: int = 200,
    errors: dict[str, str] | None = None,
    values: dict | None = None,
    shortage: int = 0,
):
    form_values = (
        dict(values)
        if values is not None
        else {
            "items": [{"name": "", "qty": 1, "price": ""}],
            "request_note": "",
            "link": "",
        }
    )
    if not form_values.get("items"):
        form_values["items"] = [{"name": "", "qty": 1, "price": ""}]

    return render(
        request,
        "pots/join.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "editing": False,
            "shortage": shortage,
            "values": form_values,
            "errors": errors or {},
        },
        status_code=status,
    )


@router.get("/{pot_id}/join", summary="참여 신청 화면", response_class=HTMLResponse)
def join_pot_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot, is_host, my_participation, can_join = pot_service.get_pot_detail(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")

    if is_host:
        raise HTTPException(status_code=400, detail="총대는 본인이 개설한 팟에 참여 신청할 수 없어요")
    if my_participation is not None:
        raise HTTPException(status_code=400, detail="이미 참여 신청했거나 참여 중인 팟이에요")
    if not can_join:
        raise HTTPException(status_code=400, detail="현재 참여 신청할 수 없는 팟이에요")

    return _render_join_page(request, user, pot)


@router.post(
    "/{pot_id}/join",
    dependencies=[Depends(verify_csrf)],
    summary="참여 신청 제출 처리",
    response_class=HTMLResponse,
    status_code=303,
)
def join_pot(
    pot_id: int,
    request: Request,
    request_note: str = Form(""),
    link: str = Form(""),
    item_name: list[str] = Form([], description="주문 상품명 목록"),
    item_qty: list[str] = Form([], description="주문 수량 목록 (1개 이상)"),
    item_price: list[str] = Form([], description="주문 단가 목록 (100원 이상)"),
    photo: UploadFile | None = File(None),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot, _, _, _ = pot_service.get_pot_detail(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")

    raw_items: list[dict] = []
    parsed_items: list[OrderItemInput] = []
    errors: dict[str, str] = {}

    row_count = max(len(item_name), len(item_qty), len(item_price))
    for i in range(row_count):
        n = item_name[i] if i < len(item_name) else ""
        q_str = item_qty[i] if i < len(item_qty) else "1"
        p_str = item_price[i] if i < len(item_price) else ""

        if not n.strip() and not q_str.strip() and not p_str.strip():
            continue

        raw_items.append({"name": n, "qty": q_str, "price": p_str})
        try:
            parsed_items.append(OrderItemInput(name=n, qty=int(q_str), price=int(p_str)))
        except ValidationError as e:
            errors["items"] = _msg(e.errors()[0])
        except ValueError:
            errors["items"] = "주문 항목의 수량과 단가는 숫자로 입력해 주세요"

    values = {
        "items": raw_items,
        "request_note": request_note,
        "link": link,
    }

    if errors:
        return _render_join_page(request, user, pot, status=400, errors=errors, values=values)

    try:
        data = ParticipationCreateForm(
            items=parsed_items,
            request_note=request_note,
            link=link,
        )
    except ValidationError as e:
        for err in e.errors():
            errors[str(err["loc"][0]) if err["loc"] else "items"] = _msg(err)
        return _render_join_page(request, user, pot, status=400, errors=errors, values=values)

    try:
        image_path = _save_join_photo(photo)
    except InvalidPhoto as e:
        return _render_join_page(request, user, pot, status=400, errors={"photo": str(e)}, values=values)

    try:
        pot_service.join_pot(db, pot_id, user, data, image_path=image_path)
    except pot_service.CannotJoinPot as e:
        _delete_join_photo(image_path)
        return _render_join_page(
            request,
            user,
            pot,
            status=400,
            errors={"join": str(e)},
            values=values,
        )
    except pot_service.InsufficientPointsError as e:
        _delete_join_photo(image_path)
        return _render_join_page(
            request,
            user,
            pot,
            status=400,
            errors={"balance": str(e)},
            values=values,
            shortage=e.shortage,
        )

    return RedirectResponse(f"/pots/{pot_id}/joined", status_code=303)

@router.get(
    "/{pot_id}/joined",
    summary="참여 신청 완료 및 내 신청 현황 화면",
    response_class=HTMLResponse,
)
def pot_joined_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot, participation = pot_service.get_my_participation_status(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.ParticipationNotFound:
        raise HTTPException(status_code=404, detail="참여 신청 내역이 없어요")
    # 취소·환불된 신청은 취소·환불 완료 화면에서 보여 줌
    if participation.status in (ParticipationStatus.CANCELED.value, ParticipationStatus.REFUNDED.value):
        return RedirectResponse(f"/pots/{pot_id}/canceled", status_code=303)

    return render(
        request,
        "pots/joined.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "participation": participation,
        },
    )

# ---------- 수령 확인 · 정산 결과 화면 및 수령 확인 처리 ----------
CONFIRMED_STATUSES = {ParticipationStatus.CONFIRMED.value, ParticipationStatus.SETTLED.value}
JOINED_STATUSES = {ParticipationStatus.ACCEPTED.value} | CONFIRMED_STATUSES


def _get_my_joined_participation(db: Session, pot_id: int, user: User):
    """확정된(ACCEPTED 이후) 내 신청과 팟 조회. 없으면 404"""
    try:
        pot, participation = pot_service.get_my_participation_status(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.ParticipationNotFound:
        raise HTTPException(status_code=404, detail="참여 신청 내역이 없어요")
    if participation.status not in JOINED_STATUSES:
        raise HTTPException(status_code=404, detail="확정된 참여 신청이 없어요")
    return pot, participation


@router.get("/{pot_id}/progress", summary="수령 확인 화면 (참여자)", response_class=HTMLResponse)
def pot_progress_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    pot, participation = _get_my_joined_participation(db, pot_id, user)
    return render(
        request,
        "pots/progress.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "my_participation": participation,
            # 27 정산 보류: 내가 낸 처리 중 신고 (없으면 None)
            "report": next((r for r in pot.open_reports if r.user_id == user.id), None),
        },
    )


@router.get("/{pot_id}/confirmed", summary="수령 확인 완료 화면 (참여자)", response_class=HTMLResponse)
def pot_confirmed_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    pot, participation = _get_my_joined_participation(db, pot_id, user)
    if participation.status not in CONFIRMED_STATUSES:
        return RedirectResponse(f"/pots/{pot_id}/progress", status_code=303)
    return render(
        request,
        "pots/confirmed.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "participation": participation,
            "settled": pot.status == PotStatus.SETTLED.value,
        },
    )


@router.get("/{pot_id}/settled", summary="정산 완료 화면 (총대)", response_class=HTMLResponse)
def pot_settled_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot = pot_service.get_pot_applications_for_host(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotPotHost:
        raise HTTPException(status_code=403, detail="총대만 정산 결과를 볼 수 있어요")
    if pot.status != PotStatus.SETTLED.value:
        return RedirectResponse(f"/pots/{pot_id}/requests", status_code=303)

    # 받은 금액과 정산 전 잔액은 SETTLE 원장 기록에서 가져옴 (화면에는 양수 값만 넘김)
    entry = pot_service.get_settle_entry(db, pot_id, user)
    if entry is not None:
        received = abs(entry.amount)
        balance_before = entry.balance_after - entry.amount
    else:
        # 정산받을 참여자가 없어서 원장 기록이 없는 경우
        received = 0
        balance_before = user.balance
    return render(
        request,
        "pots/settled.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "received": received,
            "balance_before": balance_before,
        },
    )


@router.post(
    "/{pot_id}/confirm",
    dependencies=[Depends(verify_csrf)],
    summary="수령 확인 (전원 확인 시 자동 정산)",
    response_class=HTMLResponse,
    status_code=303,
)
def confirm_receipt_action(
    pot_id: int,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot_service.confirm_receipt(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.ParticipationNotFound:
        raise HTTPException(status_code=404, detail="확정된 참여 신청이 없어요")
    except (pot_service.InvalidPotState, pot_service.InvalidParticipationState) as e:
        raise HTTPException(status_code=400, detail=str(e) or "수령 확인할 수 없는 상태예요")

    return RedirectResponse(f"/pots/{pot_id}/confirmed", status_code=303)

# ---------- 팟 댓글 작성 ----------
@router.post(
    "/{pot_id}/comments",
    dependencies=[Depends(verify_csrf)],
    summary="팟 댓글 작성",
    response_class=HTMLResponse,
    status_code=303,
)
def create_pot_comment_action(
    pot_id: int,
    content: str = Form("", description="댓글 내용 (1~300자)"),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot_service.create_comment(db, pot_id, user, content=content)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.InvalidPotState as e:
        raise HTTPException(status_code=400, detail=str(e) or "댓글을 작성할 수 없어요")

    return RedirectResponse(f"/pots/{pot_id}", status_code=303)

# ---------- 문제 신고 · 신고 해결 ----------
def _report_page(request: Request, user: User, pot: Pot, values: dict, errors: dict, status_code: int = 200):
    return render(
        request,
        "pots/report.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "reasons": REPORT_REASONS,
            "values": values,
            "errors": errors,
        },
        status_code=status_code,
    )


def _get_pot_for_report(db: Session, pot_id: int, user: User) -> Pot:
    try:
        return pot_service.get_pot_for_report(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.ParticipationNotFound:
        raise HTTPException(status_code=403, detail="확정된 참여자만 문제를 신고할 수 있어요")
    except (pot_service.InvalidPotState, pot_service.InvalidParticipationState) as e:
        raise HTTPException(status_code=400, detail=str(e) or "신고할 수 없는 상태예요")


@router.get("/{pot_id}/report", summary="문제 신고 화면 (참여자)", response_class=HTMLResponse)
def report_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    pot = _get_pot_for_report(db, pot_id, user)
    return _report_page(request, user, pot, {"reason": "", "detail": ""}, {})


@router.post(
    "/{pot_id}/report",
    dependencies=[Depends(verify_csrf)],
    summary="문제 신고 (정산 보류)",
    response_class=HTMLResponse,
    status_code=303,
)
def report_action(
    pot_id: int,
    request: Request,
    reason: str = Form(""),
    detail: str = Form(""),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    pot = _get_pot_for_report(db, pot_id, user)
    values = {"reason": reason, "detail": detail}
    try:
        data = ReportForm(reason=reason, detail=detail)
    except ValidationError as e:
        errors = {str(err["loc"][0]): _msg(err) for err in e.errors()}
        return _report_page(request, user, pot, values, errors, status_code=400)

    try:
        pot_service.create_report(db, pot_id, user, data)
    except (pot_service.InvalidPotState, pot_service.InvalidParticipationState) as e:
        raise HTTPException(status_code=400, detail=str(e) or "신고할 수 없는 상태예요")

    return RedirectResponse(f"/pots/{pot_id}/progress", status_code=303)


@router.post(
    "/{pot_id}/resolve",
    dependencies=[Depends(verify_csrf)],
    summary="신고 해결 확인 (신고자, 수령 확인 포함)",
    response_class=HTMLResponse,
    status_code=303,
)
def resolve_report_action(
    pot_id: int,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot_service.resolve_report(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotReporter:
        raise HTTPException(status_code=403, detail="신고한 사람만 해결 확인을 할 수 있어요")
    except pot_service.InvalidPotState as e:
        raise HTTPException(status_code=400, detail=str(e) or "정산 보류 중인 팟이 아니에요")

    # 해결 확인은 수령 확인을 겸하므로 수령 확인 완료 화면으로
    return RedirectResponse(f"/pots/{pot_id}/confirmed", status_code=303)


# ---------- 팟 취소 · 전액 환불 · 취소 완료 화면 ----------
@router.get("/{pot_id}/cancel", summary="팟 취소 확인 화면 (총대)", response_class=HTMLResponse)
def cancel_pot_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot = pot_service.get_pot_applications_for_host(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotPotHost:
        raise HTTPException(status_code=403, detail="총대만 팟을 취소할 수 있어요")
    if pot.status != PotStatus.RECRUITING.value:
        raise HTTPException(status_code=400, detail="주문 전(모집 중)인 팟만 취소할 수 있어요")

    return render(
        request,
        "pots/cancel.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "refund_total": pot_service.cancel_refund_total(pot),
        },
    )


@router.post(
    "/{pot_id}/cancel",
    dependencies=[Depends(verify_csrf)],
    summary="팟 취소 (보관 포인트 전액 환불)",
    response_class=HTMLResponse,
    status_code=303,
)
def cancel_pot_action(
    pot_id: int,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot_service.cancel_pot(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotPotHost:
        raise HTTPException(status_code=403, detail="총대만 팟을 취소할 수 있어요")
    except pot_service.InvalidPotState as e:
        raise HTTPException(status_code=400, detail=str(e) or "취소할 수 없는 상태예요")

    return RedirectResponse(f"/pots/{pot_id}/canceled", status_code=303)


@router.post(
    "/{pot_id}/refund-all",
    dependencies=[Depends(verify_csrf)],
    summary="총대 전액 환불 (정산 보류 중)",
    response_class=HTMLResponse,
    status_code=303,
)
def refund_all_action(
    pot_id: int,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot_service.refund_all_pot(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    except pot_service.NotPotHost:
        raise HTTPException(status_code=403, detail="총대만 전액 환불할 수 있어요")
    except pot_service.InvalidPotState as e:
        raise HTTPException(status_code=400, detail=str(e) or "전액 환불할 수 없는 상태예요")

    return RedirectResponse(f"/pots/{pot_id}/canceled", status_code=303)


def _cancel_reason(pot: Pot) -> str:
    """취소된 팟의 사유: 마감까지 목표 금액 미달로 자동 취소, 주문 뒤 정산 보류에서 취소했으면 전액 환불, 아니면 총대 취소"""
    if pot_service.is_expired_by_deadline(pot):
        return "마감까지 목표 금액 미달"
    return "전액 환불" if pot.ordered_at is not None else "총대가 취소"


@router.get("/{pot_id}/canceled", summary="취소·환불 완료 화면", response_class=HTMLResponse)
def pot_canceled_page(
    pot_id: int,
    request: Request,
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    try:
        pot, _, _, _ = pot_service.get_pot_detail(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")
    # 취소·환불된 신청도 찾아야 해서 상태와 상관없이 내 신청을 고름
    participation = next((p for p in pot.participations if p.user_id == user.id), None)

    if pot.host_id == user.id:
        # 총대: 팟이 취소됐을 때만. 참여자에게 돌려준 포인트 합계를 보여 줌
        if pot.status != PotStatus.CANCELED.value:
            return RedirectResponse(f"/pots/{pot_id}", status_code=303)
        refund = sum(
            p.held_amount
            for p in pot.participations
            if not p.is_host and p.status == ParticipationStatus.REFUNDED.value
        )
        reason = _cancel_reason(pot)
    else:
        # 참여자: 내 신청이 취소·환불됐을 때만
        if participation is None:
            raise HTTPException(status_code=404, detail="참여 신청 내역이 없어요")
        if participation.status == ParticipationStatus.CANCELED.value:
            reason = "신청 취소"
        elif participation.status == ParticipationStatus.REFUNDED.value:
            if pot.status == PotStatus.CANCELED.value:
                reason = _cancel_reason(pot)
            else:
                reason = "주문 전에 수락되지 않음"
        else:
            return RedirectResponse(f"/pots/{pot_id}/joined", status_code=303)
        refund = participation.held_amount

    return render(
        request,
        "pots/canceled.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "refund": refund,
            "reason": reason,
        },
    )


# ---------- 팟 상세 조회 (정적 경로 /new 보다 아래에 배치) ----------
@router.get("/{pot_id}", summary="팟 상세 조회 화면", response_class=HTMLResponse)
def pot_detail(
    pot_id: int,
    request: Request,
    user: User | None = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        pot, is_host, my_participation, can_join = pot_service.get_pot_detail(db, pot_id, user)
    except pot_service.PotNotFound:
        raise HTTPException(status_code=404, detail="존재하지 않는 팟이에요")

    return render(
        request,
        "pots/detail.html",
        {
            "user": user,
            "active_tab": "home",
            "pot": pot,
            "is_host": is_host,
            "my_participation": my_participation,
            "can_join": can_join,
        },
    )