"""#71 쓰지 않는 신청 사진 파일 삭제 · 고아 파일 정리 테스트"""
import os
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import Participation, ParticipationStatus, Pot, PotStatus, User
from app.services import photos
from app.services import pots as pot_service
from tests.test_concurrency import _form, _member, _pot, _user

PNG = bytes.fromhex("89504e470d0a1a0a") + b"\x00" * 32


@pytest.fixture(autouse=True)
def photo_dir(tmp_path, monkeypatch):
    """사진은 테스트용 임시 폴더에 저장"""
    fake = replace(get_settings(), upload_dir=str(tmp_path))
    monkeypatch.setattr(photos, "get_settings", lambda: fake)
    folder = tmp_path / "participations"
    folder.mkdir()
    return folder


def _photo(folder, name="a" * 32) -> str:
    """사진 파일을 만들고 DB에 저장하는 주소를 돌려줌"""
    (folder / f"{name}.png").write_bytes(PNG)
    return f"/uploads/participations/{name}.png"


def _exists(folder, image_path) -> bool:
    return (folder / image_path.rsplit("/", 1)[1]).exists()


def _with_photo(db, folder, pot, user, status, name="a" * 32):
    part = _member(db, pot, user, status)
    part.image_path = _photo(folder, name)
    db.commit()
    return part


def _setup(db, status=ParticipationStatus.PENDING.value, pot_status=PotStatus.RECRUITING.value):
    host = _user(db, "host1234@duksung.ac.kr")
    member = _user(db, "member01@duksung.ac.kr")
    pot = _pot(db, host, status=pot_status)
    return host, member, pot


def test_leave_deletes_photo(db, photo_dir):
    host, member, pot = _setup(db)
    part = _with_photo(db, photo_dir, pot, member, ParticipationStatus.PENDING.value)
    path = part.image_path

    pot_service.cancel_participation(db, pot.id, part.id, member)

    assert not _exists(photo_dir, path)
    db.expire_all()
    assert db.get(Participation, part.id).image_path is None


def test_reject_deletes_photo(db, photo_dir):
    host, member, pot = _setup(db)
    part = _with_photo(db, photo_dir, pot, member, ParticipationStatus.PENDING.value)
    path = part.image_path

    pot_service.reject_participation(db, pot.id, part.id, host, "품절이에요")

    assert not _exists(photo_dir, path)
    db.expire_all()
    assert db.get(Participation, part.id).image_path is None


def test_cancel_pot_deletes_photos(db, photo_dir):
    host, member, pot = _setup(db)
    part = _with_photo(db, photo_dir, pot, member, ParticipationStatus.ACCEPTED.value)
    path = part.image_path

    pot_service.cancel_pot(db, pot.id, host)

    assert not _exists(photo_dir, path)
    db.expire_all()
    assert db.get(Participation, part.id).image_path is None


def test_order_deletes_photos_of_refunded_pending(db, photo_dir):
    host, member, pot = _setup(db)
    other = _user(db, "member02@duksung.ac.kr")
    kept = _with_photo(db, photo_dir, pot, member, ParticipationStatus.ACCEPTED.value, name="b" * 32)
    pending = _with_photo(db, photo_dir, pot, other, ParticipationStatus.PENDING.value, name="c" * 32)

    pot_service.order_pot(db, pot.id, host)

    assert _exists(photo_dir, kept.image_path)  # 확정 참여자 사진은 그대로
    assert not (photo_dir / ("c" * 32 + ".png")).exists()


def test_expired_pot_deletes_photos(db, photo_dir):
    host, member, pot = _setup(db)
    part = _with_photo(db, photo_dir, pot, member, ParticipationStatus.PENDING.value)
    path = part.image_path
    pot.goal_amount = 999_999
    pot.deadline = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()

    assert pot_service.expire_overdue_pots(db) == [pot.id]
    assert not _exists(photo_dir, path)


def test_refund_all_deletes_photos(db, photo_dir):
    host, member, pot = _setup(db, pot_status=PotStatus.ON_HOLD.value)
    part = _with_photo(db, photo_dir, pot, member, ParticipationStatus.ACCEPTED.value)
    path = part.image_path

    pot_service.refund_all_pot(db, pot.id, host)

    assert not _exists(photo_dir, path)


def test_settled_pot_keeps_photos(db, photo_dir):
    # 정산 완료 팟 상세에서도 확정 참여자 사진을 보여 주므로 유지
    host, member, pot = _setup(db, pot_status=PotStatus.ARRIVED.value)
    part = _with_photo(db, photo_dir, pot, member, ParticipationStatus.ACCEPTED.value)

    pot_service.confirm_receipt(db, pot.id, member)

    db.expire_all()
    assert db.get(Pot, pot.id).status == PotStatus.SETTLED.value
    assert _exists(photo_dir, part.image_path)
    assert db.get(Participation, part.id).image_path is not None


def test_rejoin_replaces_old_photo_after_commit(db, photo_dir):
    # 예전 데이터처럼 거절된 신청에 사진이 남아 있을 때, 새 사진으로 재신청하면 예전 파일 삭제
    host, member, pot = _setup(db)
    part = _with_photo(db, photo_dir, pot, member, ParticipationStatus.REJECTED.value)
    old = part.image_path
    new = _photo(photo_dir, "d" * 32)

    pot_service.join_pot(db, pot.id, member, _form(10000), image_path=new)

    assert not _exists(photo_dir, old)
    assert _exists(photo_dir, new)
    db.expire_all()
    assert db.get(Participation, part.id).image_path == new


def test_failed_rejoin_keeps_old_photo(db, photo_dir):
    host, member, pot = _setup(db)
    part = _with_photo(db, photo_dir, pot, member, ParticipationStatus.REJECTED.value)
    old = part.image_path
    member.balance = 0  # 잔액 부족으로 재신청 실패
    db.commit()

    with pytest.raises(pot_service.InsufficientPointsError):
        pot_service.join_pot(db, pot.id, member, _form(10000), image_path=_photo(photo_dir, "d" * 32))

    assert _exists(photo_dir, old)
    db.expire_all()
    assert db.get(Participation, part.id).image_path == old


def test_join_without_photo(db, photo_dir):
    host, member, pot = _setup(db)
    part = pot_service.join_pot(db, pot.id, member, _form(10000))
    pot_service.cancel_participation(db, pot.id, part.id, member)  # 사진 없이 취소해도 오류 없음
    assert db.get(Participation, part.id).image_path is None


def test_missing_file_does_not_fail_request(db, photo_dir):
    host, member, pot = _setup(db)
    part = _with_photo(db, photo_dir, pot, member, ParticipationStatus.PENDING.value)
    (photo_dir / part.image_path.rsplit("/", 1)[1]).unlink()  # 파일이 이미 없음

    pot_service.cancel_participation(db, pot.id, part.id, member)
    db.expire_all()
    assert db.get(Participation, part.id).status == ParticipationStatus.CANCELED.value


def test_find_and_delete_orphan_photos(db, photo_dir):
    host, member, pot = _setup(db)
    used = _with_photo(db, photo_dir, pot, member, ParticipationStatus.PENDING.value, name="1" * 32)
    _photo(photo_dir, "2" * 32)  # DB가 안 가리키는 오래된 파일
    _photo(photo_dir, "3" * 32)  # DB가 안 가리키지만 방금 올라온 파일 (업로드 중일 수 있음)
    old = time.time() - 2 * 3600
    for name in ("1" * 32, "2" * 32):
        os.utime(photo_dir / f"{name}.png", (old, old))

    orphans = photos.find_orphan_photos(db, min_age_minutes=60)
    assert [p.name for p in orphans] == ["2" * 32 + ".png"]

    # dry-run: 목록만, 지우지 않음
    assert photos.cleanup_orphan_photos(db, delete=False, min_age_minutes=60) == orphans
    assert (photo_dir / ("2" * 32 + ".png")).exists()

    # 삭제 옵션: DB가 참조하지 않는 오래된 파일만 삭제
    photos.cleanup_orphan_photos(db, delete=True, min_age_minutes=60)
    assert not (photo_dir / ("2" * 32 + ".png")).exists()
    assert _exists(photo_dir, used.image_path)
    assert (photo_dir / ("3" * 32 + ".png")).exists()
