"""참여 신청 사진 보여 주기 (/uploads/participations/파일명)"""
import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.dependencies import require_login
from app.models import User
from app.services.photos import upload_dir

router = APIRouter(tags=["공동구매 팟 (화면)"])

# 저장할 때 만든 이름(uuid hex 32자 + 허용 확장자)만 받음. 경로 이동(../) 차단
_FILENAME = re.compile(r"^[0-9a-f]{32}\.(jpg|jpeg|png|gif|webp)$")


@router.get(
    "/uploads/participations/{filename}",
    summary="참여 신청 사진",
    response_class=FileResponse,
    responses={404: {"description": "없는 사진"}},
)
def participation_photo(filename: str, user: User = Depends(require_login)):
    path = upload_dir() / filename
    if not _FILENAME.match(filename) or not path.is_file():
        raise HTTPException(status_code=404, detail="사진을 찾을 수 없어요")
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400"})
