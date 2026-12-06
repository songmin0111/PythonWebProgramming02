"""팟 서비스 공통: 예외, 팟 조회, 상태 선점(_claim), 환불 헬퍼"""
from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload

from app.models import Comment, LedgerType, Participation, ParticipationStatus, Pot, User
from app.services.photos import discard_photo
from app.services.wallet import change_balance, sync_loaded


# ---------- 예외 ----------
class PotNotFound(Exception):
    """존재하지 않는 공동구매 팟"""


class NotPotHost(Exception):
    """해당 팟의 총대가 아님"""


class ParticipationNotFound(Exception):
    """존재하지 않는 참여 신청"""


class NotParticipationOwner(Exception):
    """해당 참여 신청의 작성자가 아님"""


class InvalidParticipationState(Exception):
    """현재 신청 상태에서 할 수 없는 동작 (예: 수락 대기가 아닌 신청의 수락·거절)"""


class CannotJoinPot(Exception):
    """참여 신청 불가 조건 (모집 종료·마감 경과·총대 본인·중복 신청 등)"""


class InvalidPotState(Exception):
    """현재 팟 상태에서 수행할 수 없는 동작"""


class NotReporter(Exception):
    """처리 중인 문제 신고의 신고자가 아님"""


# ---------- 공통 헬퍼 ----------
def _load_pot(
    db: Session,
    pot_id: int,
    *,
    host: bool = True,
    users: bool = True,
    items: bool = False,
    comments: bool = False,
    reports: bool = False,
) -> Pot:
    """팟 하나를 필요한 연결만 함께 불러옴 (없으면 PotNotFound).
    host: 총대, users: 신청과 신청자, items: 신청과 주문 항목, comments: 댓글과 작성자, reports: 신고"""
    options = []
    if host:
        options.append(joinedload(Pot.host))
    if users:
        options.append(joinedload(Pot.participations).joinedload(Participation.user))
    if items:
        options.append(joinedload(Pot.participations).joinedload(Participation.items))
    if comments:
        options.append(joinedload(Pot.comments).joinedload(Comment.user))
    if reports:
        options.append(joinedload(Pot.reports))
    pot = db.scalars(select(Pot).options(*options).where(Pot.id == pot_id)).unique().first()
    if pot is None:
        raise PotNotFound
    return pot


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


# ---------- 팟 취소 · 전액 환불 ----------
def _load_pot_for_host(db: Session, pot_id: int, user: User) -> Pot:
    pot = _load_pot(db, pot_id)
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


# ---------- 문제 신고 · 신고 해결 ----------
def _load_pot_for_report(db: Session, pot_id: int) -> Pot:
    pot = _load_pot(db, pot_id, reports=True)
    return pot
