"""공동구매 팟 생성 및 목록 조회 비즈니스 로직 (라우터가 아닌 서비스에 배치)"""
from datetime import datetime, timezone

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models import (
    Comment,
    LedgerEntry,
    LedgerType,
    OrderItem,
    Participation,
    ParticipationStatus,
    Pot,
    PotCategory,
    PotStatus,
    Report,
    ReportStatus,
    User,
)
from app.schemas.pots import (
    ParticipationCreateForm,
    ParticipationUpdateForm,
    PotCreateForm,
    PotUpdateForm,
    ReportForm,
)
from app.services.photos import discard_photo
from app.services.wallet import InsufficientPointsError, change_balance, sync_loaded  # noqa: F401 (InsufficientPointsError는 라우터가 pot_service로 씀)


def _claim(db: Session, obj, from_statuses: set[str], to_status: str, **values) -> bool:
    """상태가 아직 from_statuses일 때만 to_status로 바꾸는 조건부 UPDATE (선점).
    같은 팟·신청을 두 요청이 동시에 처리해도 한 요청만 True를 받으므로, 환불·정산이 두 번 일어나지 않음.
    바꾼 값은 세션에 읽어 둔 객체에도 반영. 커밋은 호출한 쪽에서"""
    model = type(obj)
    rowcount = db.execute(
        update(model)
        .where(model.id == obj.id, model.status.in_(from_statuses))
        .values(status=to_status, **values)
        .execution_options(synchronize_session=False)
    ).rowcount
    if rowcount != 1:
        return False
    sync_loaded(db, model, obj.id, status=to_status, **values)
    return True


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
            # 총대 주문만으로 목표 금액을 채우면 바로 모집 완료 시각 기록
            recruited_at=datetime.now(timezone.utc) if item_total >= data.goal_amount else None,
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
FINISHED_POT_STATUSES = (PotStatus.SETTLED.value, PotStatus.CANCELED.value)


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

    # 정산 완료·취소된 팟은 목록에서 뺌 (상세 주소와 마이 화면에서는 계속 볼 수 있음)
    stmt = stmt.where(Pot.status.not_in(FINISHED_POT_STATUSES))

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


# 참여 신청 제출용 예외
class CannotJoinPot(Exception):
    """참여 신청 불가 조건 (모집 종료·마감 경과·총대 본인·중복 신청 등)"""


class InvalidPotState(Exception):
    """현재 팟 상태에서 수행할 수 없는 동작"""


class NotReporter(Exception):
    """처리 중인 문제 신고의 신고자가 아님"""
    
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
    
# 참여 신청 조회
def get_my_participation_status(
    db: Session,
    pot_id: int,
    user: User,
) -> tuple[Pot, Participation]:
    """참여 신청 완료·현황 화면(/pots/{pot_id}/joined)용 팟 및 내 참여 신청 조회"""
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

    part_stmt = (
        select(Participation)
        .options(
            joinedload(Participation.user),
            joinedload(Participation.items),
            joinedload(Participation.pot).joinedload(Pot.host),
        )
        .where(
            Participation.pot_id == pot.id,
            Participation.user_id == user.id,
        )
    )
    participation = db.scalars(part_stmt).unique().first()
    if participation is None:
        raise ParticipationNotFound

    return pot, participation

# 참여 신청 제출 (신규 및 REJECTED/CANCELED 재신청 처리)
def join_pot(
    db: Session,
    pot_id: int,
    user: User,
    data: ParticipationCreateForm,
    image_path: str | None = None,
) -> Participation:
    """공동구매 팟 참여 신청 제출:
    - 모집 중(RECRUITING), 마감 전, 총대 아님, 진행 중 중복 신청 아님 검증
    - REJECTED·CANCELED 이력이 있으면 기존 레코드 갱신(재신청)
    - 잔액 >= 주문 합계 + 배송비(최대치) 검증 (부족 시 InsufficientPointsError(shortage))
    - 단일 트랜잭션으로 잔액 차감 + participations(PENDING) + order_items + ledger(HOLD) 처리
    """
    pot_stmt = (
        select(Pot)
        .options(
            joinedload(Pot.host),
            joinedload(Pot.participations).joinedload(Participation.items),
        )
        .where(Pot.id == pot_id)
    )
    pot = db.scalars(pot_stmt).unique().first()
    if pot is None:
        raise PotNotFound

    if pot.host_id == user.id:
        raise CannotJoinPot("총대는 본인이 개설한 팟에 참여 신청할 수 없어요")

    if pot.status != PotStatus.RECRUITING.value:
        raise CannotJoinPot("현재 모집 중인 팟이 아니에요")

    deadline = pot.deadline
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    if deadline <= datetime.now(timezone.utc):
        raise CannotJoinPot("모집 마감 시각이 지났어요")

    existing = db.scalar(
        select(Participation)
        .options(joinedload(Participation.items))
        .where(Participation.pot_id == pot.id, Participation.user_id == user.id)
    )
    blocked_statuses = {
        ParticipationStatus.PENDING.value,
        ParticipationStatus.ACCEPTED.value,
        ParticipationStatus.CONFIRMED.value,
        ParticipationStatus.SETTLED.value,
    }
    if existing is not None and existing.status in blocked_statuses:
        raise CannotJoinPot("이미 참여 신청했거나 참여 중인 팟이에요")

    applicant = db.scalar(select(User).where(User.id == user.id))
    if applicant is None:
        raise CannotJoinPot("회원 정보를 찾을 수 없어요")

    item_total = sum(item.qty * item.price for item in data.items)
    held_amount = item_total + pot.delivery_fee

    if applicant.balance < held_amount:
        raise InsufficientPointsError(shortage=held_amount - applicant.balance)

    try:
        if existing is not None:
            # REJECTED·CANCELED·REFUNDED 상태인 기존 레코드를 재신청으로 갱신 (같은 재신청이 동시에 오면 하나만)
            if not _claim(db, existing, {existing.status} - blocked_statuses, ParticipationStatus.PENDING.value):
                raise CannotJoinPot("이미 참여 신청했거나 참여 중인 팟이에요")
            existing.items.clear()
            db.flush()

            if existing.image_path != image_path:
                discard_photo(db, existing)  # 예전 사진은 커밋이 성공한 뒤에 삭제

            existing.item_total = item_total
            existing.fee_share = None
            existing.held_amount = held_amount
            existing.reject_reason = None
            existing.request_note = data.request_note
            existing.link = data.link
            existing.image_path = image_path
            existing.joined_at = datetime.now(timezone.utc)
            existing.confirmed_at = None
            participation = existing
        else:
            participation = Participation(
                pot_id=pot.id,
                user_id=applicant.id,
                item_total=item_total,
                held_amount=held_amount,
                status=ParticipationStatus.PENDING.value,
                request_note=data.request_note,
                link=data.link,
                image_path=image_path,
            )
            db.add(participation)
            db.flush()

        for item in data.items:
            db.add(
                OrderItem(
                    participation_id=participation.id,
                    name=item.name,
                    qty=item.qty,
                    price=item.price,
                )
            )

        # 잔액이 줄어드므로 음수. 동시에 다른 신청으로 잔액이 줄었으면 여기서 InsufficientPointsError
        change_balance(db, applicant.id, -held_amount, LedgerType.HOLD.value, pot.id)

        db.commit()
    except IntegrityError:
        # 같은 회원이 처음 신청하는 팟에 동시에 두 번 신청: 먼저 저장된 신청만 남고 이 요청은 안내로 돌려보냄
        db.rollback()
        raise CannotJoinPot("이미 참여 신청했거나 참여 중인 팟이에요")
    except Exception:
        db.rollback()
        raise

    db.refresh(participation)
    return participation


def has_other_applicants(pot: Pot) -> bool:
    """총대 외에 살아 있는 참여 신청(수락 대기·확정·수령 확인)이 있는지 여부.
    거절·취소·환불된 신청은 포인트를 이미 돌려받았으므로 세지 않음"""
    active = {
        ParticipationStatus.PENDING.value,
        ParticipationStatus.ACCEPTED.value,
        ParticipationStatus.CONFIRMED.value,
    }
    return any(p.user_id != pot.host_id and p.status in active for p in pot.participations)


EDIT_ONLY_RECRUITING = "모집 중인 팟만 수정할 수 있어요"


def update_pot(db: Session, pot: Pot, user: User, data: PotUpdateForm) -> Pot:
    """총대 본인의 팟 정보 수정 (모집 중일 때만, 참여 신청이 존재하면 금액 관련 필드는 수정 제한)"""
    if pot.host_id != user.id:
        raise NotPotHost
    if pot.status != PotStatus.RECRUITING.value:
        raise InvalidPotState(EDIT_ONLY_RECRUITING)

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
    if pot.status != PotStatus.RECRUITING.value:
        raise InvalidParticipationState("모집 중인 팟의 신청만 수락할 수 있어요")

    prev_total = pot.accepted_total
    was_goal_met = prev_total >= pot.goal_amount

    try:
        if not _claim(db, participation, {ParticipationStatus.PENDING.value}, ParticipationStatus.ACCEPTED.value):
            raise InvalidParticipationState("이미 처리된 신청이에요")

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

    applicant = participation.user
    cleaned_reason = reason.strip() if reason else ""

    try:
        if not _claim(
            db, participation, {ParticipationStatus.PENDING.value}, ParticipationStatus.REJECTED.value,
            reject_reason=cleaned_reason or None,
        ):
            raise InvalidParticipationState("이미 처리된 신청이에요")
        _refund(db, applicant.id, pot.id, participation.held_amount)
        discard_photo(db, participation)

        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(participation)
    return participation


class NotParticipationOwner(Exception):
    """해당 참여 신청의 작성자가 아님"""


def _get_participation_for_owner_pending(
    db: Session,
    pot_id: int,
    participation_id: int,
    user: User,
) -> tuple[Pot, Participation, User]:
    """팟·참여 신청 조회 후 신청자 본인 여부 및 PENDING 상태 검증"""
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

    if participation.user_id != user.id:
        raise NotParticipationOwner

    if participation.status != ParticipationStatus.PENDING.value:
        raise InvalidParticipationState

    return pot, participation, participation.user


def update_participation(
    db: Session,
    pot_id: int,
    participation_id: int,
    user: User,
    data: ParticipationUpdateForm,
) -> Participation:
    """총대 수락 전(PENDING) 단계에서 참여자가 주문 항목·요청사항·상품 링크를 수정"""
    pot, participation, applicant = _get_participation_for_owner_pending(
        db, pot_id, participation_id, user
    )

    new_item_total = sum(item.qty * item.price for item in data.items)
    # 기존 배송비 여유분 비율/차액을 유지하되 주문 합계 기준으로 보류 포인트 조정
    prev_held = participation.held_amount
    prev_item_total = participation.item_total
    extra_held = max(0, prev_held - prev_item_total)
    new_held_amount = new_item_total + extra_held
    diff = new_held_amount - prev_held

    try:
        # 아직 수락 대기인지 DB에서 다시 확인 (같은 순간 총대가 수락·거절했으면 수정하지 않음)
        if not _claim(db, participation, {ParticipationStatus.PENDING.value}, ParticipationStatus.PENDING.value):
            raise InvalidParticipationState("이미 처리된 신청이에요")
        if diff > 0:
            try:
                change_balance(db, applicant.id, -diff, LedgerType.HOLD.value, pot.id)  # 원장 부호: 늘면 +, 줄면 -
            except InsufficientPointsError:
                raise ValueError("보유 포인트가 부족해요")
        elif diff < 0:
            change_balance(db, applicant.id, -diff, LedgerType.REFUND.value, pot.id)

        participation.items.clear()
        db.flush()

        for item in data.items:
            participation.items.append(
                OrderItem(
                    name=item.name,
                    qty=item.qty,
                    price=item.price,
                )
            )

        participation.item_total = new_item_total
        participation.held_amount = new_held_amount
        participation.request_note = data.request_note
        participation.link = data.link

        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(participation)
    return participation


def cancel_participation(
    db: Session,
    pot_id: int,
    participation_id: int,
    user: User,
) -> Participation:
    """총대 수락 전(PENDING) 단계에서 참여 신청을 취소(CANCELED)하고 보관 포인트 환불 및 REFUND 원장 기록"""
    pot, participation, applicant = _get_participation_for_owner_pending(
        db, pot_id, participation_id, user
    )

    try:
        # 두 번 눌러도 한 번만 취소·환불
        if not _claim(db, participation, {ParticipationStatus.PENDING.value}, ParticipationStatus.CANCELED.value):
            raise InvalidParticipationState("이미 처리된 신청이에요")
        _refund(db, applicant.id, pot.id, participation.held_amount)
        discard_photo(db, participation)

        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(participation)
    return participation

def arrive_pot(db: Session, pot_id: int, user: User) -> Pot:
    """총대가 주문 완료(ORDERED) 상태인 팟의 도착을 알리고 수령 확인 대기(ARRIVED)로 전환"""
    stmt = (
        select(Pot)
        .options(
            joinedload(Pot.host),
            joinedload(Pot.participations).joinedload(Participation.user),
        )
        .where(Pot.id == pot_id)
    )
    pot = db.scalars(stmt).unique().first()
    if pot is None:
        raise PotNotFound

    if pot.host_id != user.id:
        raise NotPotHost

    if pot.status != PotStatus.ORDERED.value:
        raise InvalidPotState("주문 완료 상태인 팟만 도착 알림을 보낼 수 있어요")

    try:
        if not _claim(db, pot, {PotStatus.ORDERED.value}, PotStatus.ARRIVED.value, arrived_at=datetime.now(timezone.utc)):
            raise InvalidPotState("주문 완료 상태인 팟만 도착 알림을 보낼 수 있어요")
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(pot)
    return pot

# ---------- 주문 완료 ----------
def order_pot(db: Session, pot_id: int, user: User) -> Pot:
    """총대가 배달앱 주문 후 주문 완료(RECRUITING → ORDERED).
    남아 있는 수락 대기(PENDING) 신청은 REFUNDED로 바꾸고 보관 포인트를 환불(REFUND +)"""
    stmt = (
        select(Pot)
        .options(
            joinedload(Pot.host),
            joinedload(Pot.participations).joinedload(Participation.user),
        )
        .where(Pot.id == pot_id)
    )
    pot = db.scalars(stmt).unique().first()
    if pot is None:
        raise PotNotFound
    if pot.host_id != user.id:
        raise NotPotHost
    if pot.status != PotStatus.RECRUITING.value:
        raise InvalidPotState("모집 중인 팟만 주문 완료할 수 있어요")
    if pot.accepted_total < pot.goal_amount:
        raise InvalidPotState("확정 합계가 목표 금액을 채워야 주문할 수 있어요")

    try:
        # 두 번 눌러도 한 번만 주문 완료·대기자 환불
        if not _claim(db, pot, {PotStatus.RECRUITING.value}, PotStatus.ORDERED.value, ordered_at=datetime.now(timezone.utc)):
            raise InvalidPotState("모집 중인 팟만 주문 완료할 수 있어요")
        _refund_members(db, pot, {ParticipationStatus.PENDING.value})
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(pot)
    return pot


# ---------- 수령 확인 · 자동 정산 ----------
def confirm_receipt(db: Session, pot_id: int, user: User) -> Pot:
    """참여자가 수령 확인(ACCEPTED → CONFIRMED). 총대를 뺀 확정 참여자가 모두 확인하면 같은 트랜잭션에서 정산"""
    stmt = (
        select(Pot)
        .options(
            joinedload(Pot.host),
            joinedload(Pot.participations).joinedload(Participation.user),
        )
        .where(Pot.id == pot_id)
    )
    pot = db.scalars(stmt).unique().first()
    if pot is None:
        raise PotNotFound

    participation = next((p for p in pot.participations if p.user_id == user.id), None)
    accepted_like = {
        ParticipationStatus.ACCEPTED.value,
        ParticipationStatus.CONFIRMED.value,
        ParticipationStatus.SETTLED.value,
    }
    if participation is None or participation.status not in accepted_like:
        raise ParticipationNotFound
    if participation.is_host:
        raise InvalidParticipationState("총대는 수령 확인 대상이 아니에요")
    # 정산 보류(ON_HOLD) 중에도 수령 확인은 받아 두고, 정산은 신고가 해결된 뒤에 함
    if pot.status not in (PotStatus.ARRIVED.value, PotStatus.ON_HOLD.value):
        raise InvalidPotState("도착한 팟만 수령 확인할 수 있어요")
    if participation.status != ParticipationStatus.ACCEPTED.value:
        raise InvalidParticipationState("이미 수령 확인했어요")
    if any(r.user_id == user.id for r in pot.open_reports):
        raise InvalidParticipationState("신고가 해결됐을 때 수령 확인해 주세요")

    try:
        if not _claim(
            db, participation, {ParticipationStatus.ACCEPTED.value}, ParticipationStatus.CONFIRMED.value,
            confirmed_at=datetime.now(timezone.utc),
        ):
            raise InvalidParticipationState("이미 수령 확인했어요")
        _settle_if_all_confirmed(db, pot)

        db.commit()
    except Exception:
        db.rollback()
        raise

    # 다른 참여자가 같은 순간 수령 확인했으면 위에서는 그 사람이 아직 미확인으로 보였을 수 있어 DB에서 다시 확인
    return _settle_if_ready(db, pot.id)


def _settle_if_all_confirmed(db: Session, pot: Pot) -> None:
    """도착(ARRIVED) 상태이고 총대를 뺀 확정 참여자가 모두 수령 확인했으면 정산. 커밋은 호출한 쪽에서"""
    if pot.status != PotStatus.ARRIVED.value:
        return
    members = [p for p in pot.accepted if not p.is_host]
    if all(p.status == ParticipationStatus.CONFIRMED.value for p in members):
        _settle_pot(db, pot, members)


def _settle_if_ready(db: Session, pot_id: int) -> Pot:
    """커밋된 최신 상태를 DB에서 다시 읽어, 처리 중인 신고가 없으면 보류를 풀고 전원 수령 확인이면 정산.
    동시에 들어온 수령 확인·신고 해결 요청이 서로를 옛 상태로 보고 둘 다 정산을 건너뛰는 일을 막음"""
    db.expire_all()
    pot = _load_pot_for_report(db, pot_id)
    if pot.status not in (PotStatus.ARRIVED.value, PotStatus.ON_HOLD.value):
        return pot
    try:
        if pot.status == PotStatus.ON_HOLD.value and not pot.open_reports:
            _claim(db, pot, {PotStatus.ON_HOLD.value}, PotStatus.ARRIVED.value)
        _settle_if_all_confirmed(db, pot)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(pot)
    return pot


def _settle_pot(db: Session, pot: Pot, members: list[Participation]) -> None:
    """정산: 배송비 N빵 확정, 남은 보관 포인트 환불(REFUND +), 총대 입금(SETTLE +). 커밋은 호출한 쪽에서.
    도착(ARRIVED) → 정산 완료(SETTLED)를 조건부 UPDATE로 먼저 선점해서, 두 요청이 동시에 와도 한 번만 정산"""
    if not _claim(db, pot, {PotStatus.ARRIVED.value}, PotStatus.SETTLED.value):
        return
    fee = pot.fee_per_person  # 확정 인원(총대 포함) 기준 내림, 차액은 총대 부담
    received = 0

    for p in members:
        p.fee_share = fee
        p.status = ParticipationStatus.SETTLED.value
        received += p.item_total + fee
        _refund(db, p.user_id, pot.id, max(0, p.held_amount - p.item_total - fee))

    for p in pot.accepted:
        if p.is_host:
            p.fee_share = fee
            p.status = ParticipationStatus.SETTLED.value

    if received > 0:
        change_balance(db, pot.host_id, received, LedgerType.SETTLE.value, pot.id)


# ---------- 팟 취소 · 전액 환불 ----------
def _load_pot_for_host(db: Session, pot_id: int, user: User) -> Pot:
    stmt = (
        select(Pot)
        .options(
            joinedload(Pot.host),
            joinedload(Pot.participations).joinedload(Participation.user),
        )
        .where(Pot.id == pot_id)
    )
    pot = db.scalars(stmt).unique().first()
    if pot is None:
        raise PotNotFound
    if pot.host_id != user.id:
        raise NotPotHost
    return pot


def _refund(db: Session, user_id: int, pot_id: int, amount: int) -> None:
    """보관 포인트 환불(REFUND +). 0P면 기록하지 않음. 커밋은 호출한 쪽에서"""
    if amount > 0:
        change_balance(db, user_id, amount, LedgerType.REFUND.value, pot_id)


def _refund_members(db: Session, pot: Pot, statuses: set[str]) -> int:
    """총대를 뺀 참여자 중 statuses 상태인 신청의 보관 포인트를 전부 환불(REFUND +)하고 REFUNDED로 바꿈(사진도 삭제).
    신청마다 상태를 조건부로 선점하므로, 같은 순간 참여자가 직접 취소한 신청은 다시 환불하지 않음.
    돌려준 합계를 반환. 커밋은 호출한 쪽에서"""
    total = 0
    for p in pot.participations:
        if p.is_host or p.status not in statuses:
            continue
        if not _claim(db, p, statuses, ParticipationStatus.REFUNDED.value):
            continue
        _refund(db, p.user_id, pot.id, p.held_amount)
        discard_photo(db, p)  # 환불된 신청의 사진은 더 보여 주지 않으므로 커밋 후 삭제
        total += p.held_amount
    return total


def cancel_refund_total(pot: Pot) -> int:
    """팟을 취소하면 돌려줄 보관 포인트 합계 (확정 + 대기, 총대 몫 제외). 21 팟 취소 확인 화면용"""
    return sum(p.held_amount for p in pot.accepted + pot.pending if not p.is_host)


def cancel_pot(db: Session, pot_id: int, user: User) -> int:
    """총대가 주문 전(RECRUITING) 팟을 취소(CANCELED). 대기·확정 신청 모두 보관 포인트 전액 환불.
    돌려준 포인트 합계를 반환"""
    pot = _load_pot_for_host(db, pot_id, user)
    if pot.status != PotStatus.RECRUITING.value:
        raise InvalidPotState("주문 전(모집 중)인 팟만 취소할 수 있어요")

    try:
        # 두 번 눌러도 한 번만 취소·환불
        if not _claim(db, pot, {PotStatus.RECRUITING.value}, PotStatus.CANCELED.value):
            raise InvalidPotState("주문 전(모집 중)인 팟만 취소할 수 있어요")
        total = _refund_members(
            db,
            pot,
            {ParticipationStatus.PENDING.value, ParticipationStatus.ACCEPTED.value},
        )
        for p in pot.participations:
            if p.is_host:
                p.status = ParticipationStatus.CANCELED.value
        db.commit()
    except Exception:
        db.rollback()
        raise
    return total


def refund_all_pot(db: Session, pot_id: int, user: User) -> int:
    """정산 보류(ON_HOLD) 중인 팟을 총대가 전액 환불하고 취소(CANCELED).
    수령 확인 여부와 상관없이 확정 참여자 모두 보관 포인트 전액 환불. 돌려준 합계를 반환"""
    pot = _load_pot_for_host(db, pot_id, user)
    if pot.status != PotStatus.ON_HOLD.value:
        raise InvalidPotState("정산 보류 중인 팟만 전액 환불할 수 있어요")

    try:
        if not _claim(db, pot, {PotStatus.ON_HOLD.value}, PotStatus.CANCELED.value):
            raise InvalidPotState("정산 보류 중인 팟만 전액 환불할 수 있어요")
        total = _refund_members(
            db,
            pot,
            {ParticipationStatus.ACCEPTED.value, ParticipationStatus.CONFIRMED.value},
        )
        for r in pot.open_reports:
            r.status = ReportStatus.RESOLVED.value
        for p in pot.participations:
            if p.is_host:
                p.status = ParticipationStatus.CANCELED.value
        db.commit()
    except Exception:
        db.rollback()
        raise
    return total


# ---------- 마감 지난 팟 자동 취소·환불 ----------
def expire_overdue_pots(db: Session) -> list[int]:
    """마감이 지났는데 목표 금액을 못 채운 모집 중 팟을 취소(CANCELED)하고,
    대기·확정 신청의 맡긴 포인트를 전액 환불. 페이지를 열 때마다 불러서 확인 (별도 스케줄러 없음).
    목표 금액을 채운 팟은 총대가 주문할 수 있게 그대로 둠. 취소한 팟 id 목록을 반환"""
    now = datetime.now(timezone.utc)
    stmt = (
        select(Pot)
        .options(joinedload(Pot.participations).joinedload(Participation.user))
        .where(Pot.status == PotStatus.RECRUITING.value, Pot.deadline <= now)
    )
    expired: list[int] = []
    try:
        for pot in db.scalars(stmt).unique().all():
            if pot.accepted_total >= pot.goal_amount:
                continue
            # 같은 팟을 두 요청이 동시에 처리해도 한 번만 환불되게, 아직 모집 중일 때만 상태를 바꿈
            claimed = db.execute(
                update(Pot)
                .where(Pot.id == pot.id, Pot.status == PotStatus.RECRUITING.value)
                .values(status=PotStatus.CANCELED.value, updated_at=now)
                .execution_options(synchronize_session=False)
            ).rowcount
            if claimed != 1:
                continue
            _refund_members(
                db,
                pot,
                {ParticipationStatus.PENDING.value, ParticipationStatus.ACCEPTED.value},
            )
            for p in pot.participations:
                if p.is_host:
                    p.status = ParticipationStatus.CANCELED.value
            expired.append(pot.id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return expired


def is_expired_by_deadline(pot: Pot) -> bool:
    """마감까지 목표 금액 미달로 자동 취소된 팟인지 (주문 전, 목표 달성 기록 없음, 마감 뒤에 취소)"""
    if pot.status != PotStatus.CANCELED.value or pot.ordered_at is not None or pot.recruited_at is not None:
        return False
    deadline, changed = pot.deadline, pot.updated_at
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    if changed.tzinfo is None:
        changed = changed.replace(tzinfo=timezone.utc)
    return changed >= deadline


# ---------- 문제 신고 · 신고 해결 ----------
def _load_pot_for_report(db: Session, pot_id: int) -> Pot:
    stmt = (
        select(Pot)
        .options(
            joinedload(Pot.host),
            joinedload(Pot.participations).joinedload(Participation.user),
            joinedload(Pot.reports),
        )
        .where(Pot.id == pot_id)
    )
    pot = db.scalars(stmt).unique().first()
    if pot is None:
        raise PotNotFound
    return pot


def check_can_report(pot: Pot, user: User) -> Participation:
    """신고할 수 있는지 확인: 총대가 아닌 확정 참여자, 수령 확인 전, 도착 또는 보류 상태, 이미 낸 신고 없음"""
    participation = next((p for p in pot.participations if p.user_id == user.id), None)
    if participation is None or participation.is_host or participation.status not in (
        ParticipationStatus.ACCEPTED.value,
        ParticipationStatus.CONFIRMED.value,
        ParticipationStatus.SETTLED.value,
    ):
        raise ParticipationNotFound
    if pot.status == PotStatus.SETTLED.value:
        raise InvalidPotState("이미 정산된 팟이에요")
    if pot.status not in (PotStatus.ARRIVED.value, PotStatus.ON_HOLD.value):
        raise InvalidPotState("도착한 뒤에 문제를 신고할 수 있어요")
    if participation.status != ParticipationStatus.ACCEPTED.value:
        raise InvalidParticipationState("수령 확인한 뒤에는 신고할 수 없어요")
    if any(r.user_id == user.id for r in pot.open_reports):
        raise InvalidParticipationState("이미 신고했어요")
    return participation


def get_pot_for_report(db: Session, pot_id: int, user: User) -> Pot:
    """26 문제 신고 화면용 팟 조회 (신고 가능 여부까지 확인)"""
    pot = _load_pot_for_report(db, pot_id)
    check_can_report(pot, user)
    return pot


def create_report(db: Session, pot_id: int, user: User, data: ReportForm) -> Report:
    """참여자가 문제 신고 → 팟 정산 보류(ON_HOLD)"""
    pot = _load_pot_for_report(db, pot_id)
    check_can_report(pot, user)

    try:
        report = Report(pot_id=pot.id, user_id=user.id, reason=data.reason, detail=data.detail)
        db.add(report)
        pot.status = PotStatus.ON_HOLD.value
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(report)
    return report


def resolve_report(db: Session, pot_id: int, user: User) -> Pot:
    """신고자가 해결 확인 → 신고 RESOLVED + 내 수령 확인.
    처리 중인 신고가 더 없으면 도착(ARRIVED)으로 돌리고, 모두 수령 확인했으면 바로 정산"""
    pot = _load_pot_for_report(db, pot_id)
    if pot.status != PotStatus.ON_HOLD.value:
        raise InvalidPotState("정산 보류 중인 팟이 아니에요")
    report = next((r for r in pot.open_reports if r.user_id == user.id), None)
    if report is None:
        raise NotReporter
    participation = next(p for p in pot.participations if p.user_id == user.id)

    try:
        report.status = ReportStatus.RESOLVED.value
        if participation.status == ParticipationStatus.ACCEPTED.value:
            participation.status = ParticipationStatus.CONFIRMED.value
            participation.confirmed_at = datetime.now(timezone.utc)
        if not pot.open_reports and _claim(db, pot, {PotStatus.ON_HOLD.value}, PotStatus.ARRIVED.value):
            _settle_if_all_confirmed(db, pot)
        db.commit()
    except Exception:
        db.rollback()
        raise
    # 다른 신고자가 같은 순간 해결 확인했으면 위에서는 그 신고가 아직 처리 중으로 보였을 수 있어 다시 확인
    return _settle_if_ready(db, pot.id)


def get_settle_entry(db: Session, pot_id: int, user: User) -> LedgerEntry | None:
    """총대가 이 팟 정산으로 받은 SETTLE 원장 기록 (정산 완료 화면용)"""
    return db.scalar(
        select(LedgerEntry).where(
            LedgerEntry.user_id == user.id,
            LedgerEntry.pot_id == pot_id,
            LedgerEntry.type == LedgerType.SETTLE.value,
        )
    )

# ---------- 댓글 작성 ----------
COMMENT_MIN_LEN = 1
COMMENT_MAX_LEN = 300


def create_comment(db: Session, pot_id: int, user: User, content: str) -> Comment:
    """팟 상세 화면 댓글 작성 (존재하지 않는 팟 404, 공백/길이 초과 400)"""
    pot = db.scalar(select(Pot).where(Pot.id == pot_id))
    if pot is None:
        raise PotNotFound

    cleaned = (content or "").strip()
    if not (COMMENT_MIN_LEN <= len(cleaned) <= COMMENT_MAX_LEN):
        raise InvalidPotState(
            f"댓글은 {COMMENT_MIN_LEN}~{COMMENT_MAX_LEN}자 이내로 입력해 주세요"
        )

    try:
        comment = Comment(
            pot_id=pot.id,
            user_id=user.id,
            content=cleaned,
        )
        db.add(comment)
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(comment)
    return comment