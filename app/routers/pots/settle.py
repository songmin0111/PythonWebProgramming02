"""수령 확인, 수령 확인 완료·정산 완료 화면"""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.csrf import verify_csrf
from app.database import get_db
from app.dependencies import require_login
from app.models import PotStatus, User, ParticipationStatus
from app.routers.pots.common import TAGS
from app.services import pots as pot_service
from app.templating import render


router = APIRouter(prefix="/pots", tags=TAGS)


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
