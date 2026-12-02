"""회원가입 입력 검증. 서버가 직접 검사해서 화면(JS)만 믿지 않아요."""
import re

from pydantic import BaseModel, ValidationInfo, field_validator, model_validator

from app.core.common_passwords import COMMON_PASSWORDS
from app.models import Dorm

# 학교 이메일은 형식만 검사해요 (실제 도메인·소유 확인은 하지 않아요).
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")

PASSWORD_MIN, PASSWORD_MAX = 8, 128  # 최대 길이: 너무 긴 입력으로 서버를 느리게 하는 공격 방지


class SignupForm(BaseModel):
    school_email: str
    password: str
    password_confirm: str
    nickname: str
    dorm: str

    @field_validator("school_email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()  # 대소문자만 다른 중복 가입을 막으려고 소문자로 통일
        if len(v) > 255 or not _EMAIL_RE.match(v):
            raise ValueError("올바른 이메일 형식이 아니에요")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        if len(v) < PASSWORD_MIN:
            raise ValueError("비밀번호는 8자 이상이어야 해요")
        if len(v) > PASSWORD_MAX:
            raise ValueError("비밀번호는 128자 이하여야 해요")
        if not (re.search(r"[A-Za-z]", v) and re.search(r"\d", v)):
            raise ValueError("비밀번호는 영문과 숫자를 모두 포함해야 해요")
        if v.lower() in COMMON_PASSWORDS:
            raise ValueError("너무 흔한 비밀번호예요. 다른 비밀번호를 써 주세요")
        return v

    @field_validator("password_confirm")
    @classmethod
    def _password_confirm(cls, v: str, info: ValidationInfo) -> str:
        # password가 먼저 검사를 통과했을 때만 비교해요 (실패했으면 그 오류가 먼저 보여요).
        password = info.data.get("password")
        if password is not None and v != password:
            raise ValueError("비밀번호가 일치하지 않아요")
        return v

    @field_validator("nickname")
    @classmethod
    def _nickname(cls, v: str) -> str:
        v = v.strip()
        if not 1 <= len(v) <= 12:
            raise ValueError("닉네임은 1~12자로 입력해 주세요")
        return v

    @field_validator("dorm")
    @classmethod
    def _dorm(cls, v: str) -> str:
        if v not in {d.value for d in Dorm}:
            raise ValueError("사는 곳을 선택해 주세요")
        return v

    @model_validator(mode="after")
    def _password_not_email(self):
        # 이메일 아이디(@ 앞부분)가 비밀번호에 그대로 들어가면 추측하기 쉬워요.
        local = self.school_email.split("@")[0]
        if len(local) >= 4 and local in self.password.lower():
            raise ValueError("비밀번호에 이메일 아이디를 넣을 수 없어요")
        return self
