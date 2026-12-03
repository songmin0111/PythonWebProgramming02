"""회원 정보 JSON 응답 형식 (비밀번호 해시 등 노출 금지 항목 제외)"""
from pydantic import BaseModel, ConfigDict, Field


class MeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)  # SQLAlchemy User 객체 직접 변환 허용

    id: int = Field(description="회원 번호")
    school_email: str = Field(description="학교 이메일 (로그인 아이디)")
    nickname: str = Field(description="닉네임")
    dorm: str = Field(description="사는 곳 (가온Ⅰ관, 가온Ⅱ관, 국제기숙사)")
    balance: int = Field(description="사용 가능한 포인트")


class ErrorResponse(BaseModel):
    detail: str = Field(description="오류 메시지 (화면에 그대로 보여 줘도 되는 한국어 문장)")
