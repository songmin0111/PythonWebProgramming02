"""팟 만들기·수정, 주문 완료, 도착 알리기, 팟 취소·전액 환불"""
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import OrderItem, Participation, ParticipationStatus, Pot, PotStatus, ReportStatus, User
from app.schemas.pots import PotCreateForm, PotUpdateForm
from app.services.pots.common import (
    NotPotHost,
    InvalidPotState,
    _load_pot,
    _claim,
    _load_pot_for_host,
    _refund_members,
)
from app.services.pots.settlement import _settle_if_all_confirmed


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
    """총대 본인의 팟 정보 수정 (모집 중일 때만, 참여 신청이 존재하면 금액 관련 필드는 수정 제한).
    총대 본인 메뉴는 참여 신청이 있어도 수정 가능 (총대는 포인트를 보관하지 않아 다른 사람 돈에 영향 없음)"""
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

    try:
        if data.items is not None:
            _replace_host_items(db, pot, data.items)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(pot)
    return pot


def _replace_host_items(db: Session, pot: Pot, items) -> None:
    """총대 본인의 주문 항목을 새 목록으로 바꾸고 합계 갱신. 커밋은 호출한 쪽에서"""
    # 아직 모집 중인지 DB에서 다시 확인 (같은 순간 주문·취소됐으면 수정하지 않음)
    if not _claim(db, pot, {PotStatus.RECRUITING.value}, PotStatus.RECRUITING.value):
        raise InvalidPotState(EDIT_ONLY_RECRUITING)

    host_part = next(p for p in pot.participations if p.user_id == pot.host_id)
    host_part.items.clear()
    db.flush()
    for item in items:
        host_part.items.append(OrderItem(name=item.name, qty=item.qty, price=item.price))
    host_part.item_total = sum(item.qty * item.price for item in items)

    # 바뀐 메뉴로 목표 금액을 처음 채우면 모집 완료 시각 기록
    if pot.recruited_at is None and pot.accepted_total >= pot.goal_amount:
        pot.recruited_at = datetime.now(timezone.utc)


def arrive_pot(db: Session, pot_id: int, user: User) -> Pot:
    """총대가 주문 완료(ORDERED) 상태인 팟의 도착을 알리고 수령 확인 대기(ARRIVED)로 전환.
    총대 혼자인 팟은 수령 확인할 사람이 없으므로 바로 정산 완료(SETTLED)"""
    pot = _load_pot(db, pot_id)

    if pot.host_id != user.id:
        raise NotPotHost

    if pot.status != PotStatus.ORDERED.value:
        raise InvalidPotState("주문 완료 상태인 팟만 도착 알림을 보낼 수 있어요")

    try:
        if not _claim(db, pot, {PotStatus.ORDERED.value}, PotStatus.ARRIVED.value, arrived_at=datetime.now(timezone.utc)):
            raise InvalidPotState("주문 완료 상태인 팟만 도착 알림을 보낼 수 있어요")
        _settle_if_all_confirmed(db, pot)  # 참여자가 있으면 아직 아무도 확인 전이라 정산하지 않음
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
    pot = _load_pot(db, pot_id)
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
