"""팟 화면 공통: 폼 예시 문구, 주문 항목 폼 파싱, 신청 사진 저장"""
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile
from pydantic import ValidationError

from app.models import PotCategory
from app.schemas.pots import OrderItemInput
from app.services.photos import delete_photo_file, upload_dir


TAGS = ["공동구매 팟 (화면)"]


HTML = {"content": {"text/html": {}}}


CATEGORIES = [c.value for c in PotCategory]


# 팟 만들기 칸별 예시 문구 (카테고리 -> 칸 이름 -> 예시). 카테고리를 바꾸면 app.js가 placeholder를 교체
FIELD_EXAMPLES = {
    "배달": {
        "title": "예: 마라탕 같이 시켜요",
        "site_name": "예: 배달의민족 · 라화쿵부",
        "description": "예: 마라탕 같이 시켜서 배달비 나눠요. 픽업 시간 맞춰주세요!",
        "pickup_place": "예: 가온1관 1층 로비",
        "item_name": "예: 마라탕 2단계",
    },
    "식료품": {
        "title": "예: 생수 2L 24병 나눠 사요",
        "site_name": "예: 쿠팡",
        # 물건을 나눠 사는 경우: 총대가 나눔 단위와 1인 몫 금액을 적고, 참여자는 그 몫을 신청
        "description": "예: 24병 12,000원 → 6병씩 3,000원으로 나눠요.",
        "pickup_place": "예: 가온2관 택배 보관함 앞",
        "item_name": "예: 생수 2L 6병",
    },
    "생필품": {
        "title": "예: 다이소 휴지 나눠 사요",
        "site_name": "예: 다이소몰",
        "description": "예: 다이소에서 묶음 상품 사서 1개씩 나눠요.",
        "pickup_place": "예: 국제기숙사 1층 라운지",
        "item_name": "예: 3겹 휴지 30롤",
    },
    "기타": {
        "title": "예: 같이 살 물건을 적어주세요",
        "site_name": "예: 쿠팡",
        "description": "예: 함께 구매할 물품과 수령 시간을 적어주세요.",
        "pickup_place": "예: 가온1관 1층 로비",
        "item_name": "예: 상품 이름",
    },
}


# 템플릿 변수 약속(description_examples: 카테고리 -> 멤버에게 전할 말 예시 문구)
DESCRIPTION_EXAMPLES = {c: ex["description"] for c, ex in FIELD_EXAMPLES.items()}


DEFAULT_REJECT_REASONS = [
    "메뉴 품절",
    "금액·수량 불일치",
    "수령 시간·장소 안 맞음",
    "기타",
]


def _msg(err: dict) -> str:
    return err["msg"].removeprefix("Value error, ")


def _parse_items(
    item_name: list[str],
    item_qty: list[str],
    item_price: list[str],
    default_qty: str = "1",
) -> tuple[list[dict], list[OrderItemInput], dict[str, str]]:
    """반복 입력된 주문 항목 폼(상품명·수량·단가 목록)을 줄 단위로 검증.
    (화면에 다시 채울 입력값, 검증된 항목, 오류)를 돌려줌. 세 칸이 모두 빈 줄은 건너뜀"""
    raw_items: list[dict] = []
    parsed_items: list[OrderItemInput] = []
    errors: dict[str, str] = {}

    row_count = max(len(item_name), len(item_qty), len(item_price))
    for i in range(row_count):
        n = item_name[i] if i < len(item_name) else ""
        q_str = item_qty[i] if i < len(item_qty) else default_qty
        p_str = item_price[i] if i < len(item_price) else ""

        if not n.strip() and not q_str.strip() and not p_str.strip():
            continue

        raw_items.append({"name": n, "qty": q_str, "price": p_str})
        try:
            parsed_items.append(OrderItemInput(name=n, qty=int(q_str), price=int(p_str)))
        except ValidationError as e:
            errors["items"] = _msg(e.errors()[0])
        except ValueError:
            errors["items"] = "주문 항목의 수량과 단가는 숫자로 입력해 주세요"
    return raw_items, parsed_items, errors


# ---------- 참여 신청 제출 ----------
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


PHOTO_MAX_BYTES = 5 * 1024 * 1024  # 5MB


class InvalidPhoto(Exception):
    """올릴 수 없는 사진 (확장자, 크기, 이미지 아님)"""


def _is_image(head: bytes) -> bool:
    """파일 앞부분(매직 넘버)으로 실제 이미지인지 확인 (확장자만 바꾼 파일 차단)"""
    return (
        head.startswith(bytes.fromhex("ffd8ff"))  # JPEG
        or head.startswith(bytes.fromhex("89504e470d0a1a0a"))  # PNG
        or head[:6] in (b"GIF87a", b"GIF89a")  # GIF
        or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")  # WEBP
    )


def _save_join_photo(photo: UploadFile | None) -> str | None:
    """사진을 검사해 저장하고 화면용 주소(/uploads/participations/파일명)를 돌려줌. 사진이 없으면 None"""
    if photo is None or not photo.filename:
        return None
    ext = Path(photo.filename).suffix.lower()
    if ext not in PHOTO_EXTS:
        raise InvalidPhoto("사진은 jpg, png, gif, webp 파일만 올릴 수 있어요")
    data = photo.file.read(PHOTO_MAX_BYTES + 1)
    if len(data) > PHOTO_MAX_BYTES:
        raise InvalidPhoto("사진은 5MB 이하로 올려 주세요")
    if not _is_image(data[:12]):
        raise InvalidPhoto("이미지 파일만 올릴 수 있어요")
    folder = upload_dir()
    folder.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}{ext}"
    (folder / filename).write_bytes(data)
    return f"/uploads/participations/{filename}"


def _delete_join_photo(image_path: str | None) -> None:
    """신청이 실패하면 방금 저장한 사진을 지움"""
    delete_photo_file(image_path)
