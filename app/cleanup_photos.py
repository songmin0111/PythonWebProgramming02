"""DB가 가리키지 않는 참여 신청 사진(고아 파일) 정리

    python -m app.cleanup_photos              # 지울 파일 목록만 보기 (dry-run)
    python -m app.cleanup_photos --delete     # 실제로 삭제
    python -m app.cleanup_photos --min-age 30 # 최근 30분 이내 파일은 제외 (기본 60분)
"""
import argparse

from app.database import SessionLocal
from app.services.photos import cleanup_orphan_photos, upload_dir


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="DB가 가리키지 않는 참여 신청 사진 파일 정리")
    parser.add_argument("--delete", action="store_true", help="실제로 삭제 (없으면 목록만 보여 줌)")
    parser.add_argument("--min-age", type=int, default=60, help="최근 N분 이내 파일은 업로드 중일 수 있어 제외 (기본 60)")
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        orphans = cleanup_orphan_photos(db, delete=args.delete, min_age_minutes=args.min_age)

    for f in orphans:
        print(f.name)
    action = "삭제했어요" if args.delete else "찾았어요 (지우려면 --delete)"
    print(f"{upload_dir()}에서 고아 사진 {len(orphans)}개를 {action}")


if __name__ == "__main__":
    main()
