"""총대 신청 관리·수락·거절, 주문 완료, 도착 알리기"""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.csrf import verify_csrf
from app.database import get_db
from app.dependencies import require_login
from app.models import PotStatus, User
from app.routers.pots.common import TAGS, DEFAULT_REJECT_REASONS
from app.services import pots as pot_service
from app.templating import render


router = APIRouter(prefix="/pots", tags=TAGS)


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
