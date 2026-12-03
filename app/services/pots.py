"""공동구매 팟 생성 및 목록 조회 비즈니스 로직 (라우터가 아닌 서비스에 배치)"""
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    OrderItem,
    Participation,
    ParticipationStatus,
    Pot,
    PotCategory,
    PotStatus,
    User,
)
from app.schemas.pots import PotCreateForm


def create_pot(db: Session, host: User, data: PotCreateForm) -> Pot:
    """팟(RECRUITING) + 총대 본인 신청(ACCEPTED, held_amount=0) + 주문 항목을 한 트랜잭션으로 처리
    하나라도 실패하면 전부 롤백 (총대는 포인트를 보관하지 않으므로 ledger 기록 없음)"""
    item_total = sum(item.qty * item.price for item in data.items)
    try:
        pot = Pot(
            host_id=host.id,
            title=data.title,
            description=data.description,
            category=data.category,
            site_name=data.site_name,
            goal_amount=data.goal_amount,
            delivery_fee=data.delivery_fee,
            free_delivery_min=data.free_delivery_min,
            pickup_place=data.pickup_place,
            deadline=data.deadline,
            status=PotStatus.RECRUITING.value,
        )
        db.add(pot)
        db.flush()  # pot.id 확보 (커밋 전)

        host_participation = Participation(
            pot_id=pot.id,
            user_id=host.id,
            item_total=item_total,
            held_amount=0,  # 총대는 포인트를 보관하지 않음
            status=ParticipationStatus.ACCEPTED.value,
        )
        db.add(host_participation)
        db.flush()  # host_participation.id 확보 (커밋 전)

        for item in data.items:
            db.add(
                OrderItem(
                    participation_id=host_participation.id,
                    name=item.name,
                    qty=item.qty,
                    price=item.price,
                )
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(pot)
    return pot


# 반환 타입을 list[dict] -> list[Pot]으로 변경 & sort="new" 반영
def list_pots(
    db: Session,
    q: str = "",
    category: str = "",
    sort: str = "deadline",
) -> list[Pot]:
    """공동구매 팟 목록·검색·필터 조회 (템플릿 약속에 맞춰 Pot 모델 리스트 반환)"""
    stmt = select(Pot).options(
        joinedload(Pot.host),
        joinedload(Pot.participations),
    )

    # 카테고리 필터링
    if category and category in {c.value for c in PotCategory}:
        stmt = stmt.where(Pot.category == category)

    # 검색어 필터링 (제목, 구매 사이트명, 멤버에게 전할 말)
    keyword = q.strip()
    if keyword:
        pattern = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                Pot.title.ilike(pattern),
                Pot.site_name.ilike(pattern),
                Pot.description.ilike(pattern),
            )
        )

    # 정렬 (기본: 모집 중 우선 + 마감 임박순, new: 최신순)
    if sort == "new":
        stmt = stmt.order_by(Pot.created_at.desc(), Pot.id.desc())
    else:
        stmt = stmt.order_by(
            (Pot.status != PotStatus.RECRUITING.value).asc(),
            Pot.deadline.asc(),
        )

    return list(db.scalars(stmt).unique().all())

# 템플릿 변수 약속(my_pot_ids: set[int]) 조회용 함수
def get_my_pot_ids(db: Session, user: User | None) -> set[int]:
    """로그인한 회원이 신청(수락 대기·확정·수령 확인) 중인 팟 ID 집합 반환"""
    if user is None:
        return set()
    active_statuses = (
        ParticipationStatus.PENDING.value,
        ParticipationStatus.ACCEPTED.value,
        ParticipationStatus.CONFIRMED.value,
    )
    stmt = select(Participation.pot_id).where(
        Participation.user_id == user.id,
        Participation.status.in_(active_statuses),
    )
    return set(db.scalars(stmt).all())