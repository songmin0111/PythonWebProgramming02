"""팟 목록·검색, 상세, 내 신청 현황, 댓글"""
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.timeutil import as_utc
from app.models import Comment, Participation, ParticipationStatus, Pot, PotCategory, PotStatus, User
from app.services.pots.common import ParticipationNotFound, InvalidPotState, _load_pot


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


def get_pot_detail(
    db: Session,
    pot_id: int,
    user: User | None,
) -> tuple[Pot, bool, Participation | None, bool]:
    """팟 상세 조회 및 사용자 역할별 상태(is_host, my_participation, can_join) 반환"""
    pot = _load_pot(db, pot_id, items=True, comments=True)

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

    is_before_deadline = as_utc(pot.deadline) > datetime.now(timezone.utc)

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
    pot = _load_pot(db, pot_id, items=True)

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


# ---------- 댓글 작성 ----------
COMMENT_MIN_LEN = 1


COMMENT_MAX_LEN = 300


def create_comment(db: Session, pot_id: int, user: User, content: str) -> Comment:
    """팟 상세 화면 댓글 작성 (존재하지 않는 팟 404, 공백/길이 초과 400)"""
    pot = _load_pot(db, pot_id, host=False, users=False)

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
