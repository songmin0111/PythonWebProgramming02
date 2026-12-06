"""문제 신고·신고 해결"""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.csrf import verify_csrf
from app.database import get_db
from app.dependencies import require_login
from app.models import Pot, User
from app.routers.pots.common import TAGS, _msg
from app.schemas.pots import REPORT_REASONS, ReportForm
from app.services import pots as pot_service
from app.templating import render


router = APIRouter(prefix="/pots", tags=TAGS)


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
