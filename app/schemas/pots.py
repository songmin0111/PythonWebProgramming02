"""공동구매 팟 생성·수정 입력 검증 (화면 JS 검사와 별개로 서버에서 직접 검증)"""
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, field_validator, model_validator

from app.models import PotCategory

# DB 컬럼 최대 길이(app/models.py의 String(N))와 동일하게 제한
TITLE_MIN, TITLE_MAX = 1, 100
DESCRIPTION_MIN, DESCRIPTION_MAX = 1, 200
SITE_NAME_MIN, SITE_NAME_MAX = 1, 50
PICKUP_PLACE_MIN, PICKUP_PLACE_MAX = 1, 100

# 화면의 datetime-local 입력은 시간대가 없으므로 한국 시간(KST)으로 보고 UTC로 바꿔 저장
KST = timezone(timedelta(hours=9))
ITEM_NAME_MIN, ITEM_NAME_MAX = 1, 100
QTY_MIN, QTY_MAX = 1, 99
PRICE_MIN = 100
# 금액 칸 최대값: 너무 큰 숫자는 DB(SQLite 정수 범위)에 넣을 때 500 오류가 나므로 미리 막음
AMOUNT_MAX = 10_000_000
REQUEST_NOTE_MAX = 100
LINK_MAX = 300


REPORT_REASONS = ["미도착", "수량 다름", "상품 문제", "기타"]
REPORT_DETAIL_MAX = 300


class ReportForm(BaseModel):
    """문제 신고 입력 (26). reason은 사유 칩, detail은 자세한 내용(선택)"""
    reason: str
    detail: str | None = None

    @field_validator("reason")
    @classmethod
    def check_reason(cls, v: str) -> str:
        v = (v or "").strip()
        if v not in REPORT_REASONS:
            raise ValueError("신고 사유를 골라 주세요")
        return v

    @field_validator("detail")
    @classmethod
    def check_detail(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        if len(v) > REPORT_DETAIL_MAX:
            raise ValueError(f"자세한 내용은 {REPORT_DETAIL_MAX}자 이하로 적어 주세요")
        return v or None


class OrderItemInput(BaseModel):
    """총대 또는 참여자의 개별 주문 항목"""
    name: str
    qty: int
    price: int

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not ITEM_NAME_MIN <= len(v) <= ITEM_NAME_MAX:  # DB OrderItem.name String(100) 제약과 일치
            raise ValueError("상품명은 1~100자로 입력해 주세요")
        return v

    @field_validator("qty")
    @classmethod
    def _qty(cls, v: int) -> int:
        if v < QTY_MIN:
            raise ValueError("수량을 1개 이상 입력해 주세요")
        if v > QTY_MAX:
            raise ValueError(f"수량은 {QTY_MAX}개까지 입력할 수 있어요")
        return v

    @field_validator("price")
    @classmethod
    def _price(cls, v: int) -> int:
        if v < PRICE_MIN:
            raise ValueError("상품 단가는 100원 이상이어야 해요")
        if v > AMOUNT_MAX:
            raise ValueError("상품 단가는 1,000만 원 이하로 입력해 주세요")
        return v


class PotCreateForm(BaseModel):
    """공동구매 팟 만들기 입력값 검증 스키마"""
    title: str
    description: str
    category: str
    site_name: str
    goal_amount: int
    delivery_fee: int
    free_delivery_min: int | None = None
    pickup_place: str
    deadline: datetime
    items: list[OrderItemInput]

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = v.strip()
        if not TITLE_MIN <= len(v) <= TITLE_MAX:  # DB Pot.title String(100) 제약과 일치
            raise ValueError("제목을 1~100자로 입력해 주세요")
        return v

    @field_validator("description")
    @classmethod
    def _description(cls, v: str) -> str:
        v = v.strip()
        if not DESCRIPTION_MIN <= len(v) <= DESCRIPTION_MAX:  # DB Pot.description String(200) 제약과 일치
            raise ValueError("멤버에게 전할 말은 1~200자로 입력해 주세요")
        return v

    @field_validator("category")
    @classmethod
    def _category(cls, v: str) -> str:
        if v not in {c.value for c in PotCategory}:
            raise ValueError("올바른 카테고리를 선택해 주세요")
        return v

    @field_validator("site_name")
    @classmethod
    def _site_name(cls, v: str) -> str:
        v = v.strip()
        if not SITE_NAME_MIN <= len(v) <= SITE_NAME_MAX:  # DB Pot.site_name String(50) 제약과 일치
            raise ValueError("구매 사이트(가게명)는 1~50자로 입력해 주세요")
        return v

    @field_validator("goal_amount")
    @classmethod
    def _goal_amount(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("목표 금액은 0원보다 커야 해요")
        if v > AMOUNT_MAX:
            raise ValueError("목표 금액은 1,000만 원 이하로 입력해 주세요")
        return v

    @field_validator("delivery_fee")
    @classmethod
    def _delivery_fee(cls, v: int) -> int:
        if v < 0:
            raise ValueError("배송비는 0원 이상이어야 해요")
        if v > AMOUNT_MAX:
            raise ValueError("배송비는 1,000만 원 이하로 입력해 주세요")
        return v

    @field_validator("free_delivery_min")
    @classmethod
    def _free_delivery_min(cls, v: int | None) -> int | None:
        if v is not None and v <= 0:
            raise ValueError("무료배달 기준 금액은 0원보다 커야 해요")
        if v is not None and v > AMOUNT_MAX:
            raise ValueError("무료배달 기준 금액은 1,000만 원 이하로 입력해 주세요")
        return v

    @field_validator("pickup_place")
    @classmethod
    def _pickup_place(cls, v: str) -> str:
        v = v.strip()
        if not PICKUP_PLACE_MIN <= len(v) <= PICKUP_PLACE_MAX:  # DB Pot.pickup_place String(100) 제약과 일치
            raise ValueError("수령 장소는 1~100자로 입력해 주세요")
        return v

    @field_validator("deadline")
    @classmethod
    def _deadline(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            v = v.replace(tzinfo=KST)
        v = v.astimezone(timezone.utc)
        if v <= datetime.now(timezone.utc):
            raise ValueError("마감 시각은 현재 시각보다 이후여야 해요")
        return v

    @field_validator("items")
    @classmethod
    def _items(cls, v: list[OrderItemInput]) -> list[OrderItemInput]:
        if not v:
            raise ValueError("총대 본인의 주문 항목을 1개 이상 입력해 주세요")
        return v

    @model_validator(mode="after")
    def _check_amounts(self):
        if self.free_delivery_min is not None and self.free_delivery_min < self.goal_amount:
            raise ValueError("무료배달 기준 금액은 목표 금액보다 작을 수 없어요")
        return self


class PotUpdateForm(BaseModel):
    """공동구매 팟 정보 수정 입력값 검증 스키마"""
    title: str
    description: str
    category: str
    site_name: str
    goal_amount: int
    delivery_fee: int
    free_delivery_min: int | None = None
    pickup_place: str
    deadline: datetime
    items: list[OrderItemInput] | None = None  # 총대 본인 메뉴. None이면 기존 메뉴 유지

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = v.strip()
        if not TITLE_MIN <= len(v) <= TITLE_MAX:
            raise ValueError("제목을 1~100자로 입력해 주세요")
        return v

    @field_validator("description")
    @classmethod
    def _description(cls, v: str) -> str:
        v = v.strip()
        if not DESCRIPTION_MIN <= len(v) <= DESCRIPTION_MAX:
            raise ValueError("멤버에게 전할 말은 1~200자로 입력해 주세요")
        return v

    @field_validator("category")
    @classmethod
    def _category(cls, v: str) -> str:
        if v not in {c.value for c in PotCategory}:
            raise ValueError("올바른 카테고리를 선택해 주세요")
        return v

    @field_validator("site_name")
    @classmethod
    def _site_name(cls, v: str) -> str:
        v = v.strip()
        if not SITE_NAME_MIN <= len(v) <= SITE_NAME_MAX:
            raise ValueError("구매 사이트(가게명)는 1~50자로 입력해 주세요")
        return v

    @field_validator("goal_amount")
    @classmethod
    def _goal_amount(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("목표 금액은 0원보다 커야 해요")
        if v > AMOUNT_MAX:
            raise ValueError("목표 금액은 1,000만 원 이하로 입력해 주세요")
        return v

    @field_validator("delivery_fee")
    @classmethod
    def _delivery_fee(cls, v: int) -> int:
        if v < 0:
            raise ValueError("배송비는 0원 이상이어야 해요")
        if v > AMOUNT_MAX:
            raise ValueError("배송비는 1,000만 원 이하로 입력해 주세요")
        return v

    @field_validator("free_delivery_min")
    @classmethod
    def _free_delivery_min(cls, v: int | None) -> int | None:
        if v is not None and v <= 0:
            raise ValueError("무료배달 기준 금액은 0원보다 커야 해요")
        if v is not None and v > AMOUNT_MAX:
            raise ValueError("무료배달 기준 금액은 1,000만 원 이하로 입력해 주세요")
        return v

    @field_validator("pickup_place")
    @classmethod
    def _pickup_place(cls, v: str) -> str:
        v = v.strip()
        if not PICKUP_PLACE_MIN <= len(v) <= PICKUP_PLACE_MAX:
            raise ValueError("수령 장소는 1~100자로 입력해 주세요")
        return v

    @field_validator("deadline")
    @classmethod
    def _deadline(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            v = v.replace(tzinfo=KST)
        v = v.astimezone(timezone.utc)
        if v <= datetime.now(timezone.utc):
            raise ValueError("마감 시각은 현재 시각보다 이후여야 해요")
        return v

    @field_validator("items")
    @classmethod
    def _items(cls, v: list[OrderItemInput] | None) -> list[OrderItemInput] | None:
        if v is not None and not v:
            raise ValueError("총대 본인의 주문 항목을 1개 이상 입력해 주세요")
        return v

    @model_validator(mode="after")
    def _check_amounts(self):
        if self.free_delivery_min is not None and self.free_delivery_min < self.goal_amount:
            raise ValueError("무료배달 기준 금액은 목표 금액보다 작을 수 없어요")
        return self


class ParticipationCreateForm(BaseModel):
    """공동구매 팟 참여 신청 입력값 검증 스키마"""
    items: list[OrderItemInput]
    request_note: str | None = None
    link: str | None = None

    @field_validator("items")
    @classmethod
    def _items(cls, v: list[OrderItemInput]) -> list[OrderItemInput]:
        if not v:
            raise ValueError("주문 항목을 1개 이상 입력해 주세요")
        return v

    @field_validator("request_note")
    @classmethod
    def _request_note(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if len(v) > REQUEST_NOTE_MAX:  # DB Participation.request_note String(100) 제약과 일치
            raise ValueError("요청사항은 100자 이하로 입력해 주세요")
        return v or None

    @field_validator("link")
    @classmethod
    def _link(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            return None
        if len(v) > LINK_MAX:  # DB Participation.link String(300) 제약과 일치
            raise ValueError("상품 링크는 300자 이하로 입력해 주세요")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("상품 링크는 http:// 또는 https://로 시작해야 해요")
        return v


class ParticipationUpdateForm(BaseModel):
    """참여 신청 수정 입력값 검증 스키마 (총대 수락 전 PENDING 상태에서만 수정 가능)"""
    items: list[OrderItemInput]
    request_note: str | None = None
    link: str | None = None

    @field_validator("items")
    @classmethod
    def _items(cls, v: list[OrderItemInput]) -> list[OrderItemInput]:
        if not v:
            raise ValueError("주문 항목을 1개 이상 입력해 주세요")
        return v

    @field_validator("request_note")
    @classmethod
    def _request_note(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if len(v) > REQUEST_NOTE_MAX:  # DB Participation.request_note String(100) 제약과 일치
            raise ValueError("요청사항은 100자 이하로 입력해 주세요")
        return v or None

    @field_validator("link")
    @classmethod
    def _link(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            return None
        if len(v) > LINK_MAX:  # DB Participation.link String(300) 제약과 일치
            raise ValueError("상품 링크는 300자 이하로 입력해 주세요")
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("상품 링크는 http:// 또는 https://로 시작해야 해요")
        return v