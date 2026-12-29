"""
릴스 파일을 구글 드라이브 동기화 폴더로 복사

.env에 REEL_SYNC_DIR을 넣으면 그 폴더로 복사합니다.
예: REEL_SYNC_DIR=G:\\내 드라이브\\threads-coupang-reels
(구글 드라이브 데스크톱 앱이 동기화하는 폴더 경로)

이미 복사한 파일은 reels/.synced.json에 기록해 다시 복사하지 않습니다.
"""
import json
import os
import shutil
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent
REELS_DIR = BASE_DIR / "reels"
SYNCED_PATH = REELS_DIR / ".synced.json"


def main() -> None:
    load_dotenv(BASE_DIR / ".env")
    sync_dir = os.getenv("REEL_SYNC_DIR", "").strip()
    if not sync_dir:
        print("[동기화] .env에 REEL_SYNC_DIR이 없어 건너뜁니다.")
        print("[동기화] 예: REEL_SYNC_DIR=G:\\내 드라이브\\threads-coupang-reels")
        return
    dest = Path(sync_dir)
    dest.mkdir(parents=True, exist_ok=True)

    try:
        synced = set(json.loads(SYNCED_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        synced = set()

    copied = 0
    for path in sorted(REELS_DIR.glob("*")):
        if path.suffix.lower() not in (".mp4", ".txt") or path.name in synced:
            continue
        shutil.copy2(path, dest / path.name)
        synced.add(path.name)
        copied += 1
        print(f"[동기화] 복사: {path.name} -> {dest}")
    SYNCED_PATH.write_text(
        json.dumps(sorted(synced), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[동기화] 완료, 새 파일 {copied}개")


if __name__ == "__main__":
    main()
