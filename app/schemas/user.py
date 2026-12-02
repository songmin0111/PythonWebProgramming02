"""회원 정보를 JSON으로 돌려줄 때 쓰는 모양. 비밀번호 해시처럼 밖에 나가면 안 되는 칸은 아예 넣지 않아요."""
from pydantic import BaseModel, ConfigDict, Field


class MeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)  # SQLAlchemy User 객체를 바로 넣을 수 있게 해요

    id: int = Field(description="회원 번호")
    school_email: str = Field(description="학교 이메일 (로그인 아이디)")
    nickname: str = Field(description="닉네임")
    dorm: str = Field(description="사는 곳 (가온Ⅰ관, 가온Ⅱ관, 국제기숙사)")
    balance: int = Field(description="사용 가능한 포인트")


class ErrorResponse(BaseModel):
    detail: str = Field(description="오류 메시지 (화면에 그대로 보여 줘도 되는 한국어 문장)")
