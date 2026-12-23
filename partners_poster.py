"""
쿠팡 파트너스 상품 → Threads 본문 발행 + 첫 댓글에 제휴 링크

기존 main.py(쿠팡 Wing 판매 상품용)는 그대로 두고, 쿠팡 파트너스 OPEN API 로
상품을 골라 스레드에 소개합니다.

사용자 선택: "첫 댓글에 링크 넣기"
  - 본문: 상품 소개 + "구매 링크는 첫 댓글에 남겨뒀어요 👇" CTA (URL 없음)
  - 첫 댓글: 제휴 딥링크 + 쿠팡 파트너스 공식 고지 문구

사용법:
    python partners_poster.py --category-id 1016 --dry-run
    python partners_poster.py --keyword "무선 청소기" --limit 5 --dry-run
    python partners_poster.py --url "https://www.coupang.com/vp/products/..." --dry-run
    python partners_poster.py --category-id 1016
    python partners_poster.py --category-id 1016 --no-reply-wait
    python partners_poster.py --category-id 1016 --sub-id mychannel
"""
import argparse
import html
import random
import re
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

import requests

from ai_writer import (
    AiWriterError,
    build_partners_reply_text,
    generate_partners_post_text,
)
from config import load_partners_settings
from partners_client import PartnersApiError, PartnersClient
from threads_client import ThreadsApiError, ThreadsClient

_META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
_ATTR_RE = re.compile(r"([a-zA-Z:_-]+)\s*=\s*[\"']([^\"']*)[\"']")
_URL_IN_TEXT_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def pick_product(products: list[dict], pick_index: "int | None" = None) -> dict:
    """조회 결과에서 게시할 상품 1개를 고릅니다. (기본: 랜덤)"""
    if not products:
        raise SystemExit("조회된 상품이 없습니다. 다른 카테고리/키워드로 시도해 보세요.")
    if pick_index is not None:
        if not (0 <= pick_index < len(products)):
            raise SystemExit(
                f"--pick-index 범위 오류: 0~{len(products) - 1} 사이여야 합니다."
            )
        return products[pick_index]
    return random.choice(products)


def _clean_page_title(title: str) -> str:
    cleaned = re.sub(r"\s*[|:-]\s*쿠팡(?:!)?\s*$", "", (title or "").strip()).strip()
    return cleaned or (title or "").strip()


def fetch_product_meta_from_url(url: str, timeout: int = 15) -> dict:
    """상품 페이지에서 og:title / og:image 를 가져옵니다. (best-effort, 실패 시 {})"""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ko-KR,ko;q=0.9",
    }
    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
    except requests.RequestException:
        return {}
    if resp.status_code != 200:
        return {}
    meta: dict = {}
    for tag in _META_TAG_RE.findall((resp.text or "")[:200000]):
        attrs = {k.lower(): v for k, v in _ATTR_RE.findall(tag)}
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        if key in ("og:title", "og:image", "og:description") and key not in meta:
            meta[key] = html.unescape((attrs.get("content") or "").strip())
    return meta


def ensure_affiliate_link(
    client: PartnersClient, product_url: str, sub_id: str
) -> "tuple[str, bool]":
    """상품 URL 을 파트너스 딥링크로 변환합니다. (링크, 변환성공여부)"""
    url = (product_url or "").strip()
    if not url:
        raise PartnersApiError("파트너스 링크로 변환할 상품 URL 이 없습니다.")
    link = client.create_deeplink(url, sub_id=sub_id)
    if link:
        target = link.get("shorten_url") or link.get("landing_url")
        if target:
            return target, True
    return url, False


def print_preview(post_text: str, reply_text: str, image_url: str) -> None:
    print(f"[미리보기] 본문 ({len(post_text)}자):\n{post_text}\n")
    print(f"[미리보기] 첫 댓글 ({len(reply_text)}자):\n{reply_text}\n")
    if image_url:
        print(f"[미리보기] 대표 이미지: {image_url}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="쿠팡 파트너스 상품 스레드 자동 포스팅 (제휴 링크는 첫 댓글에)"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="스레드 발행 없이 본문/첫 댓글 미리보기만"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--category-id",
        type=int,
        default=None,
        help="쿠팡 파트너스 카테고리 ID 로 베스트 상품 조회 (예: 1016 가전디지털)",
    )
    group.add_argument(
        "--keyword", type=str, default=None, help="검색 키워드로 상품 조회 (최대 10개)"
    )
    group.add_argument(
        "--url", type=str, default=None, help="단일 쿠팡 상품 URL 로 딥링크 생성"
    )
    parser.add_argument(
        "--limit", type=int, default=10, help="카테고리/검색 조회 개수 (기본 10)"
    )
    parser.add_argument(
        "--pick-index",
        type=int,
        default=None,
        help="조회 결과 중 선택할 인덱스 (0부터, 기본은 랜덤)",
    )
    parser.add_argument(
        "--sub-id",
        type=str,
        default=None,
        help="쿠팡 파트너스 추적 채널 ID (subId, 기본은 .env 값)",
    )
    parser.add_argument(
        "--reply-delay-sec",
        type=float,
        default=None,
        help="본문 발행 후 첫 댓글까지 대기 초 (기본: .env 값 또는 5초)",
    )
    parser.add_argument(
        "--no-reply-wait",
        action="store_true",
        help="본문 발행 후 대기 없이 바로 첫 댓글 발행",
    )
    parser.add_argument(
        "--no-page-meta",
        action="store_true",
        help="--url 모드에서 상품 페이지 제목/이미지 조회를 생략",
    )
    args = parser.parse_args()

    settings = load_partners_settings()
    sub_id = args.sub_id if args.sub_id is not None else settings.sub_id
    if args.no_reply_wait:
        reply_delay = 0.0
    elif args.reply_delay_sec is not None:
        reply_delay = max(0.0, args.reply_delay_sec)
    else:
        reply_delay = settings.reply_delay_sec

    # ── 상품 선택 방식 결정 ─────────────────────────────
    selection = ""
    category_id = args.category_id
    if args.url:
        selection = "url"
    elif args.keyword:
        selection = "keyword"
    elif category_id is not None:
        selection = "category"
    elif settings.category_id:
        selection = "category"
        try:
            category_id = int(settings.category_id)
        except ValueError:
            raise SystemExit(
                f"COUPANG_PARTNERS_CATEGORY_ID 값이 숫자가 아닙니다: {settings.category_id}"
            )
    else:
        raise SystemExit(
            "상품 선택 옵션이 필요합니다: --category-id <id> | --keyword <검색어> | "
            "--url <쿠팡 상품 URL> (또는 .env 의 COUPANG_PARTNERS_CATEGORY_ID)"
        )

    if not settings.gemini_api_key:
        raise SystemExit("GEMINI_API_KEY 가 설정되지 않았습니다. (.env 확인)")
    if not args.dry_run and (
        not settings.threads_user_id or not settings.threads_access_token
    ):
        raise SystemExit(
            "THREADS_USER_ID / THREADS_ACCESS_TOKEN 이 설정되지 않았습니다. (.env 확인)"
        )

    client = PartnersClient(settings.access_key, settings.secret_key)

    # ── 1. 상품 선정 ────────────────────────────────────
    if selection == "category":
        limit = min(max(args.limit, 1), 100)
        print(f"[Partners] 카테고리 {category_id} 베스트 상품 조회 (limit={limit})")
        products = client.get_best_products(category_id, limit=limit, sub_id=sub_id)
        product = pick_product(products, args.pick_index)
    elif selection == "keyword":
        limit = min(max(args.limit, 1), 10)
        print(f"[Partners] 키워드 '{args.keyword}' 상품 검색 (limit={limit})")
        products = client.search_products(args.keyword, limit=limit, sub_id=sub_id)
        product = pick_product(products, args.pick_index)
    else:
        meta = {} if args.no_page_meta else fetch_product_meta_from_url(args.url)
        product = {
            "product_id": "",
            "name": _clean_page_title(meta.get("og:title", "")),
            "price": None,
            "image_url": meta.get("og:image", ""),
            "product_url": args.url,
            "is_rocket": False,
            "is_free_shipping": False,
        }
        if not product["name"]:
            print(
                "[Partners] 경고: 상품 페이지에서 상품명을 읽지 못했습니다. "
                "상품명 없이 본문을 생성합니다."
            )

    price_text = f"{product['price']:,}원" if product.get("price") else "가격 정보 없음"
    print(f"[Partners] 선정 상품: {product.get('name') or '(상품명 없음)'} / {price_text}")
    if product.get("product_url"):
        print(f"[Partners] 상품 URL: {product['product_url']}")

    # ── 2. 제휴 딥링크 확보 ─────────────────────────────
    product_url = (product.get("product_url") or "").strip()
    converted = False
    try:
        affiliate_url, converted = ensure_affiliate_link(client, product_url, sub_id)
    except PartnersApiError as e:
        if selection == "url":
            raise SystemExit(
                f"파트너스 딥링크 생성 실패 — 링크 없이 발행할 수 없어 중단합니다: {e}"
            )
        print(f"[Partners] 경고: 딥링크 생성 실패({e}) — 상품 API 가 준 링크를 사용합니다.")
        affiliate_url = product_url
    if not converted:
        if selection == "url":
            raise SystemExit(
                "파트너스 딥링크를 만들지 못했습니다(응답에 링크 없음). 발행을 중단합니다."
            )
        print("[Partners] 경고: 딥링크 변환 결과가 비어 있어 상품 API 링크를 그대로 사용합니다.")
    print(f"[Partners] 제휴 링크: {affiliate_url}")

    # ── 3. 본문 + 첫 댓글 생성 ──────────────────────────
    print("[AI] 본문 생성 중…")
    post_text, image_url = generate_partners_post_text(
        product,
        api_key=settings.gemini_api_key,
        model=settings.gemini_model,
        style=settings.post_style,
    )
    reply_text = build_partners_reply_text(product.get("name", ""), affiliate_url)

    print_preview(post_text, reply_text, image_url)

    if _URL_IN_TEXT_RE.search(post_text):
        raise SystemExit(
            "본문에 URL 이 남아 있어 발행을 중단합니다. (링크는 첫 댓글 전용)"
        )

    if args.dry_run:
        print("[DRY-RUN] 스레드 발행을 건너뜁니다.")
        return

    # ── 4. 발행: 본문 → (대기) → 첫 댓글 ─────────────────
    threads = ThreadsClient(settings.threads_user_id, settings.threads_access_token)
    print("[Threads] 본문 발행 중…")
    post_id = threads.publish_post(post_text, image_url or None)
    print(f"[Threads] 본문 발행 완료! post_id={post_id}")

    if reply_delay > 0:
        print(f"[Threads] 첫 댓글까지 {reply_delay:g}초 대기…")
        time.sleep(reply_delay)

    try:
        reply_id = threads.publish_reply(post_id, reply_text)
    except ThreadsApiError as e:
        raise SystemExit(
            f"본문은 발행됐지만(post_id={post_id}) 첫 댓글 발행에 실패했습니다: {e}"
        )
    print(f"[Threads] 첫 댓글 발행 완료! reply_id={reply_id}")


if __name__ == "__main__":
    try:
        main()
    except (PartnersApiError, AiWriterError, ThreadsApiError) as e:
        raise SystemExit(f"오류 발생: {e}")
