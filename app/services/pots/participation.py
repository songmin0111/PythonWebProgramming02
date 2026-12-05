"""참여 신청·재신청, 신청 관리(수락·거절), 신청 수정·취소"""
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.timeutil import as_utc
from app.models import LedgerType, OrderItem, Participation, ParticipationStatus, Pot, PotStatus, User
from app.schemas.pots import ParticipationCreateForm, ParticipationUpdateForm
from app.services.photos import discard_photo
from app.services.pots.common import (
    NotPotHost,
    ParticipationNotFound,
    NotParticipationOwner,
    InvalidParticipationState,
    CannotJoinPot,
    _load_pot,
    _claim,
    _refund,
)
from app.services.wallet import InsufficientPointsError, change_balance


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
    pot = _load_pot(db, pot_id, users=False, items=True)

    if pot.host_id == user.id:
        raise CannotJoinPot("총대는 본인이 개설한 팟에 참여 신청할 수 없어요")

    if pot.status != PotStatus.RECRUITING.value:
        raise CannotJoinPot("현재 모집 중인 팟이 아니에요")

    if as_utc(pot.deadline) <= datetime.now(timezone.utc):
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


# 총대 신청 관리 · 수락 · 거절 로직 ---
def _get_pot_and_participation_for_host(
    db: Session,
    pot_id: int,
    participation_id: int,
    user: User,
) -> tuple[Pot, Participation]:
    """팟·참여 신청 조회 후 총대 권한 및 PENDING 상태 검증"""
    pot = _load_pot(db, pot_id, items=True)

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
    pot = _load_pot(db, pot_id, items=True)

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


def _get_participation_for_owner_pending(
    db: Session,
    pot_id: int,
    participation_id: int,
    user: User,
) -> tuple[Pot, Participation, User]:
    """팟·참여 신청 조회 후 신청자 본인 여부 및 PENDING 상태 검증"""
    pot = _load_pot(db, pot_id, items=True)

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
        # 원장 부호: 늘면 +, 줄면 -. 더 맡길 포인트가 모자라면 InsufficientPointsError(shortage)
        if diff > 0:
            change_balance(db, applicant.id, -diff, LedgerType.HOLD.value, pot.id)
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
