"""문제 신고·신고 해결"""
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import Participation, ParticipationStatus, Pot, PotStatus, Report, ReportStatus, User
from app.schemas.pots import ReportForm
from app.services.pots.common import (
    ParticipationNotFound,
    InvalidParticipationState,
    InvalidPotState,
    NotReporter,
    _claim,
    _load_pot_for_report,
)
from app.services.pots.settlement import _settle_if_all_confirmed, _settle_if_ready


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
