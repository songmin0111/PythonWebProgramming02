"""공동구매 팟 화면·폼 라우터 (/pots). 기능별 라우터(각각 prefix="/pots")를 하나로 모음

등록 순서가 주소 매칭 순서예요. /pots/new 같은 고정 주소가 /pots/{pot_id}보다 먼저 맞춰지도록
상세(/{pot_id})가 들어 있는 browse를 맨 마지막에 붙여요."""
from fastapi import APIRouter

from app.routers.pots import browse, cancel, form, join, manage, report, settle

router = APIRouter()
for module in (form, manage, join, settle, report, cancel, browse):
    router.include_router(module.router)
