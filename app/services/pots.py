"""공동구매 팟 생성 및 목록 조회 비즈니스 로직 (라우터가 아닌 서비스에 배치)"""
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    Comment,
    LedgerEntry,    # 거절 시 REFUND 원장 기록용
    LedgerType, # REFUND 구분용
    OrderItem,
    Participation,
    ParticipationStatus,
    Pot,
    PotCategory,
    PotStatus,
    User,
)
from app.schemas.pots import PotCreateForm, PotUpdateForm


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

class PotNotFound(Exception):
    """존재하지 않는 공동구매 팟"""


class NotPotHost(Exception):
    """해당 팟의 총대가 아님"""

# ← 신청 관리·수락·거절용 예외
class ParticipationNotFound(Exception):
    """존재하지 않는 참여 신청"""

class InvalidParticipationState(Exception):
    """수락·거절할 수 없는 신청 상태 (PENDING 아님)"""


def get_pot_detail(
    db: Session,
    pot_id: int,
    user: User | None,
) -> tuple[Pot, bool, Participation | None, bool]:
    """팟 상세 조회 및 사용자 역할별 상태(is_host, my_participation, can_join) 반환"""
    stmt = (
        select(Pot)
        .options(
            joinedload(Pot.host),
            joinedload(Pot.participations).joinedload(Participation.user),
            joinedload(Pot.participations).joinedload(Participation.items),
            joinedload(Pot.comments).joinedload(Comment.user),
        )
        .where(Pot.id == pot_id)
    )
    pot = db.scalars(stmt).unique().first()
    if pot is None:
        raise PotNotFound

    is_host = user is not None and pot.host_id == user.id

    active_statuses = {
        ParticipationStatus.PENDING.value,
        ParticipationStatus.ACCEPTED.value,
        ParticipationStatus.CONFIRMED.value,
        ParticipationStatus.SETTLED.value,
    }
    my_participation: Participation | None = None
    if user is not None:
        for p in pot.participations:
            if p.user_id == user.id and p.status in active_statuses:
                my_participation = p
                break

    deadline = pot.deadline
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    is_before_deadline = deadline > datetime.now(timezone.utc)

    can_join = (
        pot.status == PotStatus.RECRUITING.value
        and is_before_deadline
        and not is_host
        and my_participation is None
    )
    return pot, is_host, my_participation, can_join


def has_other_applicants(pot: Pot) -> bool:
    """총대 외에 유효한 참여 신청(취소 제외)이 존재하는지 여부"""
    return any(
        p.user_id != pot.host_id and p.status != ParticipationStatus.CANCELED.value
        for p in pot.participations
    )


def update_pot(db: Session, pot: Pot, user: User, data: PotUpdateForm) -> Pot:
    """총대 본인의 팟 정보 수정 (참여 신청이 존재하면 금액 관련 필드는 수정 제한)"""
    if pot.host_id != user.id:
        raise NotPotHost

    pot.title = data.title
    pot.description = data.description
    pot.category = data.category
    pot.site_name = data.site_name
    pot.pickup_place = data.pickup_place
    pot.deadline = data.deadline

    if not has_other_applicants(pot):
        pot.goal_amount = data.goal_amount
        pot.delivery_fee = data.delivery_fee
        pot.free_delivery_min = data.free_delivery_min

    db.commit()
    db.refresh(pot)
    return pot

# 총대 신청 관리 · 수락 · 거절 로직 ---
def _get_pot_and_participation_for_host(
    db: Session,
    pot_id: int,
    participation_id: int,
    user: User,
) -> tuple[Pot, Participation]:
    """팟·참여 신청 조회 후 총대 권한 및 PENDING 상태 검증"""
    pot_stmt = (
        select(Pot)
        .options(
            joinedload(Pot.host),
            joinedload(Pot.participations).joinedload(Participation.user),
            joinedload(Pot.participations).joinedload(Participation.items),
        )
        .where(Pot.id == pot_id)
    )
    pot = db.scalars(pot_stmt).unique().first()
    if pot is None:
        raise PotNotFound

    if pot.host_id != user.id:
        raise NotPotHost

    part_stmt = (
        select(Participation)
        .options(
            joinedload(Participation.user),
            joinedload(Participation.items),
        )
        .where(
            Participation.id == participation_id,
            Participation.pot_id == pot.id,
        )
    )
    participation = db.scalars(part_stmt).unique().first()
    if participation is None:
        raise ParticipationNotFound

    if participation.status != ParticipationStatus.PENDING.value:
        raise InvalidParticipationState

    return pot, participation


def get_pot_applications_for_host(db: Session, pot_id: int, user: User) -> Pot:
    """총대용 팟 신청 관리 데이터 조회 (총대 권한 검증 포함)"""
    stmt = (
        select(Pot)
        .options(
            joinedload(Pot.host),
            joinedload(Pot.participations).joinedload(Participation.user),
            joinedload(Pot.participations).joinedload(Participation.items),
        )
        .where(Pot.id == pot_id)
    )
    pot = db.scalars(stmt).unique().first()
    if pot is None:
        raise PotNotFound

    if pot.host_id != user.id:
        raise NotPotHost

    return pot


def accept_participation(
    db: Session,
    pot_id: int,
    participation_id: int,
    user: User,
) -> Participation:
    """총대가 PENDING 신청을 수락(ACCEPTED)하고, 목표 금액 최초 달성 시 recruited_at 기록"""
    pot, participation = _get_pot_and_participation_for_host(db, pot_id, participation_id, user)

    prev_total = pot.accepted_total
    was_goal_met = prev_total >= pot.goal_amount

    try:
        participation.status = ParticipationStatus.ACCEPTED.value
        db.flush()

        new_total = prev_total + participation.item_total
        if not was_goal_met and new_total >= pot.goal_amount:
            pot.recruited_at = datetime.now(timezone.utc)

        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(participation)
    return participation


def reject_participation(
    db: Session,
    pot_id: int,
    participation_id: int,
    user: User,
    reason: str = "",
) -> Participation:
    """총대가 PENDING 신청을 거절(REJECTED)하고, 보류 포인트 환불 및 REFUND 원장 기록을 단일 트랜잭션 처리"""
    pot, participation = _get_pot_and_participation_for_host(db, pot_id, participation_id, user)

    applicant = db.scalar(select(User).where(User.id == participation.user_id))
    if applicant is None:
        raise ParticipationNotFound

    cleaned_reason = reason.strip() if reason else ""

    try:
        participation.status = ParticipationStatus.REJECTED.value
        participation.reject_reason = cleaned_reason or None

        if participation.held_amount > 0:
            applicant.balance += participation.held_amount
            db.add(
                LedgerEntry(
                    user_id=applicant.id,
                    type=LedgerType.REFUND.value,
                    pot_id=pot.id,
                    amount=participation.held_amount,
                    balance_after=applicant.balance,
                )
            )

        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(participation)
    return participation
# ---