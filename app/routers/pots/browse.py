"""팟 목록·검색, 댓글, 상세 (상세 /{pot_id}는 다른 주소보다 뒤에 등록)"""
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.csrf import verify_csrf
from app.database import get_db
from app.dependencies import get_current_user, require_login
from app.models import User
from app.routers.pots.common import TAGS, CATEGORIES
from app.services import pots as pot_service
from app.templating import render


router = APIRouter(prefix="/pots", tags=TAGS)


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
