"""공동구매 팟 생성 및 목록 조회 비즈니스 로직 (라우터가 아닌 서비스에 배치)"""
from datetime import datetime, timezone

from sqlalchemy import func, or_, select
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


def list_pots(
    db: Session,
    q: str = "",
    category: str = "",
    sort: str = "deadline",
) -> list[dict]:
    """공동구매 팟 목록·검색·필터 조회 (확정 합계, 목표 달성률, 확정 인원수 함께 계산)"""
    stmt = select(Pot).options(joinedload(Pot.host))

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

    # 정렬 (기본: 모집 중 우선 + 마감 임박순, latest: 최신순)
    if sort == "latest":
        stmt = stmt.order_by(Pot.created_at.desc())
    else:
        stmt = stmt.order_by(
            (Pot.status != PotStatus.RECRUITING.value).asc(),
            Pot.deadline.asc(),
        )

    pots = list(db.scalars(stmt).all())
    if not pots:
        return []

    # 팟별 확정(ACCEPTED · CONFIRMED · SETTLED) 주문 합계 및 인원수 집계
    pot_ids = [p.id for p in pots]
    confirmed_statuses = (
        ParticipationStatus.ACCEPTED.value,
        ParticipationStatus.CONFIRMED.value,
        ParticipationStatus.SETTLED.value,
    )
    agg_rows = db.execute(
        select(
            Participation.pot_id,
            func.coalesce(func.sum(Participation.item_total), 0).label("current_amount"),
            func.count(Participation.id).label("member_count"),
        )
        .where(
            Participation.pot_id.in_(pot_ids),
            Participation.status.in_(confirmed_statuses),
        )
        .group_by(Participation.pot_id)
    ).all()

    agg_map = {
        row.pot_id: (int(row.current_amount), int(row.member_count))
        for row in agg_rows
    }

    now = datetime.now(timezone.utc)
    result = []
    for pot in pots:
        current_amount, member_count = agg_map.get(pot.id, (0, 0))
        progress = min(100, int(current_amount * 100 / pot.goal_amount)) if pot.goal_amount > 0 else 0
        deadline = pot.deadline if pot.deadline.tzinfo else pot.deadline.replace(tzinfo=timezone.utc)

        result.append(
            {
                "pot": pot,
                "current_amount": current_amount,
                "member_count": member_count,
                "progress": progress,
                "is_expired": deadline <= now,
            }
        )

    return result