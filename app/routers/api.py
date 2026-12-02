"""/api 아래 JSON 주소 모음.

화면은 Jinja2로 그리고, 새로고침 없이 바꿀 부분만 JavaScript(fetch)로 여기를 불러요.
같은 서버·같은 주소라서 로그인 쿠키가 그대로 따라오고, 출처 간 요청 허용(CORS) 설정이 필요 없어요.

규칙
- 로그인이 필요하면 Depends(require_login_api) → 로그인 안 했으면 401 JSON
- 값을 바꾸는 요청(POST·PATCH·DELETE)은 dependencies=[Depends(verify_csrf_header)]
  → 화면의 <meta name="csrf-token"> 값을 X-CSRF-Token 헤더로 보내야 해요 (app.js의 dukpotApi가 알아서 붙여요)
"""
from fastapi import APIRouter, Depends

from app.dependencies import require_login_api
from app.models import User
from app.schemas.user import ErrorResponse, MeResponse

router = APIRouter(prefix="/api", tags=["JSON API"])

UNAUTHORIZED = {401: {"model": ErrorResponse, "description": "로그인하지 않았습니다"}}


@router.get(
    "/me",
    response_model=MeResponse,
    responses=UNAUTHORIZED,
    summary="내 정보 조회",
    description="로그인한 회원의 닉네임, 사는 곳, 잔액을 돌려줍니다. 화면 상단 잔액 표시 등에 씁니다.",
)
def me(user: User = Depends(require_login_api)):
    return user
