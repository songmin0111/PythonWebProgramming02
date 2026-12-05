"""수령 확인·자동 정산, 마감 지난 팟 자동 취소"""
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload

from app.core.timeutil import as_utc
from app.models import LedgerEntry, LedgerType, Participation, ParticipationStatus, Pot, PotStatus, User
from app.services.pots.common import (
    ParticipationNotFound,
    InvalidParticipationState,
    InvalidPotState,
    _load_pot,
    _claim,
    _refund,
    _refund_members,
    _load_pot_for_report,
)
from app.services.wallet import change_balance


# ---------- 수령 확인 · 자동 정산 ----------
def confirm_receipt(db: Session, pot_id: int, user: User) -> Pot:
    """참여자가 수령 확인(ACCEPTED → CONFIRMED). 총대를 뺀 확정 참여자가 모두 확인하면 같은 트랜잭션에서 정산"""
    pot = _load_pot(db, pot_id)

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
    return as_utc(pot.updated_at) >= as_utc(pot.deadline)


def get_settle_entry(db: Session, pot_id: int, user: User) -> LedgerEntry | None:
    """총대가 이 팟 정산으로 받은 SETTLE 원장 기록 (정산 완료 화면용)"""
    return db.scalar(
        select(LedgerEntry).where(
            LedgerEntry.user_id == user.id,
            LedgerEntry.pot_id == pot_id,
            LedgerEntry.type == LedgerType.SETTLE.value,
        )
    )
