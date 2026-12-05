"""참여 신청 사진 파일 관리: 저장 폴더, 쓰지 않게 된 사진 삭제(커밋 성공 후), 고아 파일 정리"""
import logging
import time
from pathlib import Path

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Participation

logger = logging.getLogger(__name__)

_PENDING_KEY = "photos_to_delete"


def upload_dir() -> Path:
    """참여 신청 사진 폴더. Docker에서는 UPLOAD_DIR=/data/uploads (appuser가 쓸 수 있는 볼륨)"""
    return Path(get_settings().upload_dir) / "participations"


def delete_photo_file(image_path: str | None) -> None:
    """사진 파일 삭제. 경로 조작을 막으려고 파일 이름만 씀. 이미 없거나 지우지 못해도 요청은 실패시키지 않음"""
    if not image_path:
        return
    try:
        (upload_dir() / Path(image_path).name).unlink(missing_ok=True)
    except OSError:
        logger.warning("신청 사진을 지우지 못했어요: %s", image_path, exc_info=True)


def discard_photo(db: Session, participation: Participation) -> None:
    """신청의 사진을 더 쓰지 않음: DB의 image_path는 비우고, 파일은 커밋이 성공한 뒤에 지움.
    (커밋 전에 지우면 처리가 실패해 롤백됐을 때 사진만 사라짐)"""
    if participation.image_path:
        db.info.setdefault(_PENDING_KEY, []).append(participation.image_path)
        participation.image_path = None


@event.listens_for(Session, "after_commit")
def _delete_discarded_photos(session: Session) -> None:
    for image_path in session.info.pop(_PENDING_KEY, []):
        delete_photo_file(image_path)


@event.listens_for(Session, "after_rollback")
def _keep_photos_on_rollback(session: Session) -> None:
    session.info.pop(_PENDING_KEY, None)


# ---------- 고아 파일 정리 ----------
def find_orphan_photos(db: Session, min_age_minutes: int = 60) -> list[Path]:
    """DB(participations.image_path)가 가리키지 않는 사진 파일 목록.
    방금 올라와 아직 신청이 저장되지 않았을 수 있는 최근 min_age_minutes분 이내 파일은 뺌"""
    folder = upload_dir()
    if not folder.is_dir():
        return []
    used = {
        Path(p).name
        for p in db.scalars(select(Participation.image_path).where(Participation.image_path.is_not(None)))
    }
    cutoff = time.time() - min_age_minutes * 60
    return sorted(
        f for f in folder.iterdir()
        if f.is_file() and f.name not in used and f.stat().st_mtime < cutoff
    )


def cleanup_orphan_photos(db: Session, delete: bool = False, min_age_minutes: int = 60) -> list[Path]:
    """고아 사진 파일을 찾아 목록을 돌려줌. delete=True일 때만 실제로 지움 (기본은 목록만 보는 dry-run)"""
    orphans = find_orphan_photos(db, min_age_minutes)
    if delete:
        for f in orphans:
            f.unlink(missing_ok=True)
    return orphans
