"""마이 화면(/me) 조회: 참여 중 · 내가 연 팟 · 완료 내역"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models import Participation, ParticipationStatus, Pot, PotStatus, User

TABS = ["joined", "hosted", "done"]

# 아직 포인트를 팟에 맡겨 둔 신청 상태 (참여 중 탭)
ACTIVE_STATUSES = {
    ParticipationStatus.PENDING.value,
    ParticipationStatus.ACCEPTED.value,
    ParticipationStatus.CONFIRMED.value,
}
# 포인트가 돌아온 신청 상태 (완료 탭의 환불)
REFUNDED_STATUSES = {
    ParticipationStatus.REFUNDED.value,
    ParticipationStatus.REJECTED.value,
    ParticipationStatus.CANCELED.value,
}
# 끝난 팟 상태
FINISHED_POT_STATUSES = {PotStatus.SETTLED.value, PotStatus.CANCELED.value}


def _my_participations(db: Session, user: User) -> list[Participation]:
    """내 신청 전체 (총대 몫 포함), 최근 신청 순. 팟·총대·팟의 신청까지 한 번에 불러옴"""
    stmt = (
        select(Participation)
        .options(
            joinedload(Participation.pot).joinedload(Pot.host),
            joinedload(Participation.pot).joinedload(Pot.participations),
        )
        .where(Participation.user_id == user.id)
        .order_by(Participation.joined_at.desc(), Participation.id.desc())
    )
    return list(db.scalars(stmt).unique())


def is_joined(p: Participation) -> bool:
    """참여 중: 내가 참여자(총대 아님)이고 포인트를 맡겨 둔 채 팟이 아직 안 끝남"""
    return (
        not p.is_host
        and p.status in ACTIVE_STATUSES
        and p.pot.status not in FINISHED_POT_STATUSES
    )


def is_done(p: Participation) -> bool:
    """완료: 정산됐거나 포인트를 돌려받은 신청, 또는 내가 연 팟이 정산·취소로 끝남"""
    if p.is_host:
        return p.pot.status in FINISHED_POT_STATUSES
    return p.status == ParticipationStatus.SETTLED.value or p.status in REFUNDED_STATUSES


def host_received(pot: Pot) -> int:
    """총대가 정산으로 받은 포인트 (참여자 주문 + 배송비 분담 합계, 총대 몫 제외)"""
    return sum(
        p.item_total + (p.fee_share or 0)
        for p in pot.participations
        if not p.is_host and p.status == ParticipationStatus.SETTLED.value
    )


def pending_request_count(db: Session, user: User) -> int:
    """내가 연 팟(모집 중)에 들어온 수락 대기 신청 수"""
    stmt = (
        select(func.count(Participation.id))
        .join(Pot, Pot.id == Participation.pot_id)
        .where(
            Pot.host_id == user.id,
            Pot.status == PotStatus.RECRUITING.value,
            Participation.status == ParticipationStatus.PENDING.value,
        )
    )
    return int(db.scalar(stmt) or 0)


def get_my_page(db: Session, user: User, tab: str) -> dict:
    """마이 화면 변수: tab, counts, participations(joined·done 탭), pots(hosted 탭)"""
    tab = tab if tab in TABS else "joined"
    mine = _my_participations(db, user)
    joined = [p for p in mine if is_joined(p)]
    done = [p for p in mine if is_done(p)]

    counts = {
        "joined": len(joined),
        "settled": sum(1 for p in done if p.status == ParticipationStatus.SETTLED.value),
        "refunded": sum(1 for p in done if not p.is_host and p.status in REFUNDED_STATUSES),
        "pending_requests": pending_request_count(db, user),
    }

    pots: list[Pot] = []
    if tab == "hosted":
        stmt = (
            select(Pot)
            .options(joinedload(Pot.participations))
            .where(Pot.host_id == user.id)
            .order_by(Pot.created_at.desc(), Pot.id.desc())
        )
        pots = list(db.scalars(stmt).unique())

    return {
        "tab": tab,
        "counts": counts,
        "participations": joined if tab == "joined" else done if tab == "done" else [],
        "pots": pots,
    }
