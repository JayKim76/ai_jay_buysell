"""
게시된 쿠팡 상품으로 인스타그램 릴스(9:16) 자동 제작

사용법:
    python reel_maker.py                  # posted_history.json의 가장 최근 상품
    python reel_maker.py --product-id 123 # 특정 상품(sellerProductId)
    python reel_maker.py --no-ai          # Gemini 대본 없이 기본 자막 사용

동작:
    1. 쿠팡 API로 상품 상세 조회, 실제 상품 이미지 URL 수집·다운로드
    2. Gemini로 후킹·장면 자막·캡션 생성 (실패 시 기본 문구)
    3. ffmpeg로 1080x1920, 장면당 4초 슬라이드쇼 릴스 제작
    4. reels/YYYYMMDD-<상품ID>.mp4 와 같은 이름의 .txt(캡션) 저장

실제 상품 이미지가 하나도 없으면 가짜 이미지로 만들지 않고 종료합니다.
ffmpeg가 필요합니다. 없으면: winget install Gyan.FFmpeg
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

from ai_writer import summarize_product
from config import load_settings
from coupang_client import CoupangClient

BASE_DIR = Path(__file__).parent
HISTORY_PATH = BASE_DIR / "posted_history.json"
REELS_DIR = BASE_DIR / "reels"
SEOUL_TZ = ZoneInfo("Asia/Seoul")
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\malgunbd.ttf",
    r"C:\Windows\Fonts\malgun.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]


def normalize_image_url(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        return "https:" + raw
    if raw.startswith("http://"):
        return "https://" + raw[len("http://"):]
    if raw.startswith("https://"):
        return raw
    if "/" in raw:  # vendorPath 상대 경로
        return "https://image10.coupangcdn.com/image/" + raw.lstrip("/")
    # 타오바오 원본 파일명 (O1CN..._!!판매자ID_translated.jpg)은
    # 알리바바 이미지 CDN 주소로 복원할 수 있습니다.
    m = re.match(r"^(O1CN[0-9A-Za-z]+)_(?:%21%21|!!)(\d+)", raw)
    if m:
        return (
            f"https://img.alicdn.com/imgextra/i4/{m.group(2)}/"
            f"{m.group(1)}_!!{m.group(2)}.jpg"
        )
    return ""  # 그 외 파일명만으로는 주소를 만들 수 없음


def collect_image_urls(detail: dict, limit: int = 6) -> list:
    """대표 이미지 → 옵션 이미지 → 상세설명 이미지 순으로 실제 이미지 URL 수집."""
    urls: list = []

    def add(raw):
        url = normalize_image_url(raw)
        if url and url not in urls:
            urls.append(url)

    for item in detail.get("items") or []:
        images = item.get("images") or []
        for img in images:
            if img.get("imageType") == "REPRESENTATION":
                add(img.get("vendorPath"))
        for img in images:
            add(img.get("vendorPath"))

    # 상세설명 HTML 안의 이미지
    for content in detail.get("contents") or []:
        for part in content.get("contentDetails") or []:
            html = part.get("content") or ""
            for src in re.findall(r'<img[^>]+src=["\']([^"\']+)["\']', html):
                add(src)

    return urls[:limit]


def fetch_page_images(product_url: str, limit: int = 6) -> list:
    """API에 이미지 주소가 없을 때 상품페이지에서 대표 이미지를 가져옵니다."""
    if not product_url:
        return []
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ko-KR,ko;q=0.9",
    }
    try:
        resp = requests.get(product_url, headers=headers, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"[릴스] 상품페이지 조회 실패: {e}")
        return []
    html = (resp.text or "").replace("\\/", "/")
    urls: list = []

    def add(raw):
        url = normalize_image_url((raw or "").replace("\\/", "/"))
        if url and url not in urls:
            urls.append(url)

    for src in re.findall(
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html
    ):
        add(src)
    for src in re.findall(
        r'https?://[^"\'\\ ]*coupangcdn\.com/[^"\'\\ ]+\.(?:jpg|jpeg|png|webp)',
        html,
    ):
        # 썸네일 크기 표기를 큰 이미지로 교체
        add(re.sub(r"/\d+x\d+ex/", "/1000x1000ex/", src))
    return urls[:limit]


def download_images(urls: list, work_dir: Path) -> list:
    paths = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    for i, url in enumerate(urls):
        # 알리바바 CDN은 i1~i4 중 하나에 있어 순서대로 시도
        candidates = [url]
        if "img.alicdn.com/imgextra/i" in url:
            candidates = [
                re.sub(r"imgextra/i\d/", f"imgextra/i{n}/", url)
                for n in (4, 3, 2, 1)
            ]
        resp = None
        for candidate in candidates:
            try:
                resp = requests.get(candidate, headers=headers, timeout=30)
                resp.raise_for_status()
                break
            except requests.RequestException:
                resp = None
        if resp is None:
            print(f"[릴스] 이미지 다운로드 실패, 건너뜀: {url}")
            continue
        if len(resp.content) < 5000:  # 깨진/빈 이미지 제외
            continue
        ext = ".png" if resp.content[:8].startswith(b"\x89PNG") else ".jpg"
        path = work_dir / f"img{i}{ext}"
        path.write_bytes(resp.content)
        paths.append(path)
    return paths


def latest_history_product_id() -> str:
    try:
        history = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        history = []
    for entry in reversed(history):
        if entry.get("seller_product_id"):
            return str(entry["seller_product_id"])
    raise SystemExit(
        "posted_history.json에 게시 이력이 없습니다. "
        "먼저 main.py로 게시하거나 --product-id를 지정하세요."
    )


def ai_script(info: dict, api_key: str, model: str, scene_count: int) -> dict:
    """Gemini로 후킹/장면 자막/캡션 생성. 실패하면 예외."""
    prompt = f"""쿠팡 판매 상품으로 인스타그램 릴스를 만들 거야. 아래 상품 정보를 보고 JSON만 출력해줘.

[상품 정보]
- 상품명: {info['name']}
- 브랜드: {info['brand']}
- 옵션: {info['item_name']}

[대본 규칙]
제품 숏츠 구조를 따른다. 전체가 한 호흡의 문장 흐름이어야 한다.
- hook: 제품 설명이 아니라 기존 불편을 먼저 말하고 반전으로 잇는다.
  형태: "~해야 하는 ○○, 이제 ~하세요" (25자 이내). 제품 이름은 넣지 않는다.
- scenes: 장면 자막 {scene_count}개, 각 18자 이내. 순서대로
  1) 핵심 기능 하나를 동작 동사로 (원인-결과: "~하면 ~됩니다")
  2) 쓰는 법 또는 다른 제품과 다른 점
  3) 추가 용도나 상황
  마지막) "~한 분이라면" 대상 지목 + 혜택 한 줄.
  형용사(좋은, 편리한, 강력한) 대신 동작과 결과로 말한다.
- caption: 인스타그램 캡션 3줄 + 해시태그 4개

[출력 형식]
{{"hook": "후킹 문구", "scenes": ["장면 자막"], "caption": "캡션"}}

없는 내용은 지어내지 말 것. 가격·할인율은 쓰지 말 것. 구매 요구 문구는 쓰지 말 것."""
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent"
    )
    resp = requests.post(
        url,
        params={"key": api_key},
        json={"contents": [{"parts": [{"text": prompt}]}]},
        timeout=60,
    )
    body = resp.json()
    text = body["candidates"][0]["content"]["parts"][0]["text"]
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    data = json.loads(text)
    scenes = [str(s)[:30] for s in data.get("scenes") or []]
    while len(scenes) < scene_count:
        scenes.append("프로필 링크에서 확인하세요")
    return {
        "hook": str(data.get("hook") or info["name"])[:30],
        "scenes": scenes[:scene_count],
        "caption": str(data.get("caption") or ""),
    }


def default_script(info: dict, scene_count: int) -> dict:
    scenes = [info["name"][:24], "자세한 건 아래 설명 참고"] * 3
    scenes = scenes[:scene_count]
    if scenes:
        scenes[-1] = "프로필 링크에서 확인하세요"
    return {
        "hook": "이거 아는 사람?",
        "scenes": scenes,
        "caption": f"{info['name']}\n프로필 링크에서 확인하세요",
    }


def escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def build_reel(images: list, script: dict, out_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SystemExit(
            "ffmpeg가 없습니다. PowerShell에서 winget install Gyan.FFmpeg 후 "
            "새 창에서 다시 실행하세요."
        )
    font = next((f for f in FONT_CANDIDATES if Path(f).exists()), None)
    if not font:
        raise SystemExit("한글 폰트를 찾지 못했습니다.")
    font_ff = font.replace("\\", "/").replace(":", "\\:")

    work_dir = out_path.parent / f".tmp-{out_path.stem}"
    work_dir.mkdir(parents=True, exist_ok=True)
    parts = []
    for i, img in enumerate(images):
        caption = script["scenes"][i] if i < len(script["scenes"]) else ""
        vf = (
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,"
            "zoompan=z='min(zoom+0.0012,1.12)':d=120:s=1080x1920:fps=30"
        )
        if i == 0 and script["hook"]:
            vf += (
                f",drawtext=fontfile='{font_ff}'"
                f":text='{escape_drawtext(script['hook'])}'"
                ":fontsize=64:fontcolor=white:borderw=3:bordercolor=black@0.7"
                ":x=(w-text_w)/2:y=180"
            )
        if caption:
            vf += (
                f",drawtext=fontfile='{font_ff}'"
                f":text='{escape_drawtext(caption)}'"
                ":fontsize=56:fontcolor=white:borderw=3:bordercolor=black@0.7"
                ":box=1:boxcolor=black@0.45:boxborderw=18"
                ":x=(w-text_w)/2:y=h-320"
            )
        part = work_dir / f"scene{i}.mp4"
        subprocess.run(
            [ffmpeg, "-y", "-loop", "1", "-i", str(img), "-vf", vf,
             "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
             str(part)],
            check=True, capture_output=True,
        )
        parts.append(part)

    list_file = work_dir / "list.txt"
    list_file.write_text(
        "\n".join(f"file '{p.name}'" for p in parts), encoding="utf-8"
    )
    subprocess.run(
        [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
         "-c", "copy", str(out_path)],
        check=True, capture_output=True, cwd=work_dir,
    )
    shutil.rmtree(work_dir, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="게시 상품 릴스 자동 제작")
    parser.add_argument("--product-id", type=str, default=None)
    parser.add_argument("--no-ai", action="store_true")
    parser.add_argument("--max-scenes", type=int, default=4)
    parser.add_argument("--debug", action="store_true", help="이미지 원본 값 출력")
    args = parser.parse_args()

    settings = load_settings()
    product_id = args.product_id or latest_history_product_id()

    coupang = CoupangClient(
        settings.coupang_vendor_id,
        settings.coupang_access_key,
        settings.coupang_secret_key,
    )
    detail = coupang.get_product_detail(product_id)
    if not detail:
        raise SystemExit(f"상품 상세 조회 실패 (ID: {product_id})")
    info = summarize_product(detail)
    print(f"[릴스] 상품: {info['name']} (ID: {product_id})")

    if args.debug:
        for item in detail.get("items") or []:
            for img in item.get("images") or []:
                print(f"[디버그] imageType={img.get('imageType')} vendorPath={img.get('vendorPath')}")
        print(f"[디버그] contents 개수: {len(detail.get('contents') or [])}")
    urls = collect_image_urls(detail)
    if not urls:
        page_url = CoupangClient.build_product_url(detail)
        print(f"[릴스] API 이미지 없음, 상품페이지에서 조회: {page_url}")
        urls = fetch_page_images(page_url or "")
    print(f"[릴스] 실제 상품 이미지 후보 {len(urls)}개")
    if not urls:
        raise SystemExit(
            "실제 상품 이미지 주소를 찾지 못했습니다. "
            "가짜 이미지로는 만들지 않으니 이 상품은 건너뜁니다."
        )

    REELS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(SEOUL_TZ).strftime("%Y%m%d")
    out_path = REELS_DIR / f"{stamp}-{product_id}.mp4"
    if out_path.exists():
        print(f"[릴스] 이미 제작된 파일이 있어 건너뜁니다: {out_path.name}")
        return

    work_dir = REELS_DIR / f".img-{product_id}"
    work_dir.mkdir(exist_ok=True)
    try:
        images = download_images(urls, work_dir)[: args.max_scenes]
        if not images:
            raise SystemExit("이미지 다운로드에 모두 실패했습니다.")
        print(f"[릴스] 이미지 {len(images)}장으로 제작합니다.")

        if args.no_ai:
            script = default_script(info, len(images))
        else:
            try:
                script = ai_script(
                    info, settings.gemini_api_key, settings.gemini_model, len(images)
                )
            except Exception as e:
                print(f"[릴스] Gemini 대본 실패, 기본 자막 사용: {e}")
                script = default_script(info, len(images))

        build_reel(images, script, out_path)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    caption_path = out_path.with_suffix(".txt")
    product_url = CoupangClient.build_product_url(detail) or ""
    caption_path.write_text(
        script["caption"] + (f"\n\n{product_url}" if product_url else "") + "\n",
        encoding="utf-8",
    )
    print(f"[릴스] 제작 완료: {out_path}")
    print(f"[릴스] 캡션: {caption_path}")


if __name__ == "__main__":
    main()
