"""참여 신청·신청 수정·신청 취소, 내 신청 현황"""
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.csrf import verify_csrf
from app.database import get_db
from app.dependencies import require_login
from app.models import Pot, User, ParticipationStatus
from app.routers.pots.common import (
    TAGS,
    _msg,
    _parse_items,
    InvalidPhoto,
    _save_join_photo,
    _delete_join_photo,
)
from app.schemas.pots import ParticipationCreateForm, ParticipationUpdateForm
from app.services import pots as pot_service
from app.templating import render


router = APIRouter(prefix="/pots", tags=TAGS)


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

    raw_items, parsed_items, errors = _parse_items(item_name, item_qty, item_price)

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
    except pot_service.InsufficientPointsError as e:
        return _render_join_edit_page(
            request,
            user,
            pot,
            participation,
            status=400,
            errors={"balance": "보유 포인트가 부족해요"},
            values=values,
            shortage=e.shortage,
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

    raw_items, parsed_items, errors = _parse_items(item_name, item_qty, item_price)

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
