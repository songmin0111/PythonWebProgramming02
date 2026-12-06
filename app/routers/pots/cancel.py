"""팟 취소·전액 환불, 취소 완료 화면"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.csrf import verify_csrf
from app.database import get_db
from app.dependencies import require_login
from app.models import Pot, PotStatus, User, ParticipationStatus
from app.routers.pots.common import TAGS
from app.services import pots as pot_service
from app.templating import render


router = APIRouter(prefix="/pots", tags=TAGS)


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
