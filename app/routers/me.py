"""마이 화면 라우터 (/me)"""
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_login
from app.models import User
from app.services import me as me_service
from app.templating import render

router = APIRouter(tags=["마이 (화면)"])


@router.get("/me", summary="마이 화면 (참여 중 · 내가 연 팟 · 완료 내역)", response_class=HTMLResponse)
def my_page(
    request: Request,
    tab: str = Query("joined", description="joined(참여 중) · hosted(내가 연 팟) · done(완료), 잘못된 값은 joined"),
    user: User = Depends(require_login),
    db: Session = Depends(get_db),
):
    ctx = me_service.get_my_page(db, user, tab)
    ctx.update(user=user, active_tab="me", host_received=me_service.host_received)
    return render(request, "me.html", ctx)
