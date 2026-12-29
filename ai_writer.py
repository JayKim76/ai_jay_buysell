"""
Gemini API를 이용해 스레드 소개글을 자동 생성합니다.

- generate_post_text          : 쿠팡 Wing 판매 상품용 (main.py, 기존 동작 유지)
- generate_partners_post_text : 쿠팡 파트너스 상품용 본문 (링크 없음 + 첫 댓글 CTA)
- build_partners_reply_text   : 첫 댓글에 붙일 제휴 링크 + 쿠팡 파트너스 고지 문구
"""
import re

import requests

GENERATE_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)

# 첫 댓글에 제휴 링크와 함께 반드시 들어가는 공식 고지 문구 (공정위 추천보증 고지)
PARTNERS_DISCLOSURE = (
    "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
)
# 본문 끝에 붙는 CTA (링크는 본문이 아니라 첫 댓글에)
PARTNERS_CTA = "구매 링크는 첫 댓글에 남겨뒀어요 👇"
PARTNERS_FOOTER = f"{PARTNERS_CTA}\n(쿠팡 파트너스 제휴 링크 포함)"

_URL_RE = re.compile(
    r"(?:https?://|www\.)\S+|\b(?:[A-Za-z0-9가-힣-]+\.)+(?:com|co\.kr|kr|net|shop|link)\b(?:/\S*)?",
    re.IGNORECASE,
)


class AiWriterError(RuntimeError):
    pass


def summarize_product(product: dict) -> dict:
    """상품 상세 JSON에서 소개글 생성에 필요한 정보만 추출합니다."""
    name = (
        product.get("displayProductName")
        or product.get("sellerProductName")
        or "상품"
    )
    brand = product.get("brand") or ""
    items = product.get("items") or []
    first = items[0] if items else {}
    sale_price = first.get("salePrice")
    original_price = first.get("originalPrice")
    item_name = first.get("itemName") or ""

    image_url = ""
    images = first.get("images") or []
    for img in images:
        if img.get("imageType") == "REPRESENTATION" and img.get("vendorPath"):
            image_url = img["vendorPath"]
            break
    if not image_url and images:
        image_url = (images[0] or {}).get("vendorPath") or ""
    if image_url.startswith("http://"):
        image_url = "https://" + image_url[len("http://"):]
    elif image_url and not image_url.startswith("https://"):
        # vendorPath가 상대 경로인 경우 쿠팡 이미지 CDN 주소로 완성합니다.
        # 파일명만 있는 경우는 주소를 만들 수 없어 이미지 없이 게시합니다.
        if "/" in image_url:
            image_url = "https://image10.coupangcdn.com/image/" + image_url.lstrip("/")
        else:
            # 타오바오 원본 파일명에서 알리바바 CDN 주소 복원
            m = re.match(r"^(O1CN[0-9A-Za-z]+)_(?:%21%21|!!)(\d+)", image_url)
            image_url = (
                f"https://img.alicdn.com/imgextra/i4/{m.group(2)}/"
                f"{m.group(1)}_!!{m.group(2)}.jpg"
                if m else ""
            )

    return {
        "name": name,
        "brand": brand,
        "item_name": item_name,
        "sale_price": sale_price,
        "original_price": original_price,
        "image_url": image_url,
    }


def _summarize_partners_product(product: dict) -> dict:
    """파트너스 상품 dict(partner_client 정규화 형식 또는 raw 형식)에서 필요한 값만 뽑습니다."""
    name = (
        product.get("name")
        or product.get("productName")
        or product.get("displayProductName")
        or product.get("sellerProductName")
        or "상품"
    ).strip()
    price = product.get("price")
    if price is None:
        price = product.get("productPrice")
    try:
        price = (
            int(str(price).replace(",", "").replace("원", ""))
            if price not in (None, "")
            else None
        )
    except (TypeError, ValueError):
        price = None

    image_url = product.get("image_url") or product.get("productImage") or ""
    if image_url.startswith("http://"):
        image_url = "https://" + image_url[len("http://"):]

    shipping = []
    if product.get("is_rocket") or product.get("isRocket"):
        shipping.append("로켓배송")
    if product.get("is_free_shipping") or product.get("isFreeShipping"):
        shipping.append("무료배송")

    return {
        "name": name,
        "price": price,
        "image_url": image_url,
        "shipping": ", ".join(shipping),
    }


def _call_gemini(prompt: str, api_key: str, model: str) -> str:
    """Gemini generateContent 호출 후 생성된 텍스트를 반환합니다."""
    url = GENERATE_URL.format(model=model)
    try:
        resp = requests.post(
            url,
            params={"key": api_key},
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=60,
        )
    except requests.RequestException as e:
        raise AiWriterError(f"Gemini API 요청 실패: {e}")

    try:
        body = resp.json()
    except ValueError:
        raise AiWriterError(f"Gemini API 응답 파싱 실패 (HTTP {resp.status_code})")

    if resp.status_code != 200:
        raise AiWriterError(f"Gemini API 오류 (HTTP {resp.status_code}): {body}")

    try:
        return body["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError, TypeError):
        raise AiWriterError(f"Gemini API 응답에서 텍스트를 찾지 못했습니다: {body}")


def generate_post_text(
    product: dict,
    api_key: str,
    model: str,
    style: str,
    max_chars: int = 480,
    product_url: "str | None" = None,
) -> "tuple[str, str]":
    """(소개글, 대표 이미지 URL)을 반환합니다.

    product_url이 있으면 본문 뒤에 상품 링크를 붙이고, 전체가
    max_chars(스레드 500자 제한 여유분)를 넘지 않게 본문을 자릅니다.
    """
    info = summarize_product(product)

    price_line = ""
    if info["sale_price"]:
        price_line = f"판매가: {int(info['sale_price']):,}원"
        if info["original_price"] and int(info["original_price"]) > int(
            info["sale_price"]
        ):
            price_line += f" (정가 {int(info['original_price']):,}원)"

    prompt = f"""너는 SNS 마케터야. 아래 쿠팡 판매 상품을 Threads(스레드)에 홍보하는 소개글을 한국어로 작성해줘.

[상품 정보]
- 상품명: {info['name']}
- 브랜드: {info['brand']}
- 옵션: {info['item_name']}
- {price_line}

[작성 조건]
- 말투/스타일: {style}
- 400자 이내, 짧은 문장 위주
- 첫 문장은 스크롤을 멈추게 하는 후크로 시작
- 상품의 핵심 장점을 2~3개 자연스럽게 녹이기 (없는 내용은 지어내지 말 것)
- 마지막에 구매를 유도하는 한 줄 CTA (링크는 글 아래에 붙으니 '아래 링크'라고 표현, 프로필 링크라고 하지 말 것)
- 해시태그는 2~3개만 마지막에
- 이모지는 과하지 않게 2~4개
- 소개글 본문만 출력 (제목, 설명 문구, 링크 없이 — 링크는 따로 붙임)
"""

    text = _call_gemini(prompt, api_key, model)

    if product_url:
        suffix = f"\n\n{product_url}"
        room = max_chars - len(suffix)
        if len(text) > room:
            text = text[: room - 1].rstrip() + "…"
        text = text + suffix
    elif len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"
    return text, info["image_url"]


def strip_urls(text: str) -> str:
    """본문에 섞여 들어온 URL/도메인을 지웁니다. (링크는 첫 댓글 전용)"""
    cleaned = _URL_RE.sub("", text or "")
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    return cleaned.strip()


def generate_partners_post_text(
    product: dict,
    api_key: str,
    model: str,
    style: str,
    max_chars: int = 450,
    footer: "str | None" = None,
) -> "tuple[str, str]":
    """(Threads 본문, 대표 이미지 URL)을 반환합니다. 쿠팡 파트너스 상품용.

    - 본문에는 URL 을 넣지 않습니다. (제휴 링크는 첫 댓글에만)
    - 끝에 '구매 링크는 첫 댓글에 남겨뒀어요 👇' CTA 와 짧은 제휴 고지를 붙입니다.
    - 전체 길이는 max_chars(기본 450자) 이하로 맞춥니다. (Threads 500자 제한)
    """
    info = _summarize_partners_product(product)
    footer_text = PARTNERS_FOOTER if footer is None else footer.strip()
    body_budget = max_chars - (len(footer_text) + 2 if footer_text else 0)
    if body_budget < 30:
        raise AiWriterError("footer 가 너무 길어 본문을 쓸 자리가 없습니다. max_chars/footer 를 확인하세요.")

    price_line = f"- 가격: {info['price']:,}원" if info["price"] else ""
    shipping_line = f"- 배송: {info['shipping']}" if info["shipping"] else ""

    prompt = f"""너는 SNS 마케터야. 아래 쿠팡 파트너스 상품을 Threads(스레드)에 소개하는 본문을 한국어로 작성해줘.

[상품 정보]
- 상품명: {info['name']}
{price_line}
{shipping_line}

[작성 조건]
- 말투/스타일: {style}
- {body_budget}자 이내, 짧은 문장 위주
- 첫 문장은 스크롤을 멈추게 하는 후크로 시작
- 상품의 핵심 장점을 2~3개 자연스럽게 (상품명·가격·배송 정보에서 확인되는 내용만, 없는 내용은 지어내지 말 것)
- 마지막 문장은 "구매 링크는 첫 댓글에 있다"는 흐름으로 자연스럽게 마무리 (링크 문구 자체는 앱이 따로 붙임)
- URL·링크·도메인(예: coupang.com)은 본문에 절대 쓰지 말 것 — 링크는 첫 댓글에만 붙임
- 해시태그는 2~3개만 마지막에
- 이모지는 과하지 않게 2~4개
- 본문만 출력 (제목, 설명 문구 없이)
"""

    text = strip_urls(_call_gemini(prompt, api_key, model))

    if footer_text:
        body_limit = max_chars - len(footer_text) - 2  # 본문과 footer 사이 "\n\n"
        if len(text) > body_limit:
            text = (text[: body_limit - 1].rstrip() + "…") if body_limit > 1 else ""
        text = f"{text}\n\n{footer_text}".strip()
    elif len(text) > max_chars:
        text = text[: max_chars - 1].rstrip() + "…"

    if len(text) > max_chars:  # 안전장치
        text = text[: max_chars - 1].rstrip() + "…"
    return text, info["image_url"]


def build_partners_reply_text(
    product_name: str,
    affiliate_url: str,
    disclosure: "str | None" = None,
    max_chars: int = 480,
) -> str:
    """첫 댓글 본문: 상품명 + 제휴 링크 + 쿠팡 파트너스 공식 고지 문구.

    전체 길이가 max_chars(기본 480자, Threads 500자 제한) 를 넘지 않도록
    상품명을 줄여서 맞춥니다. 링크와 고지 문구는 절대 자르지 않습니다.
    """
    disclosure_text = PARTNERS_DISCLOSURE if disclosure is None else disclosure.strip()
    url = (affiliate_url or "").strip()
    if not url:
        raise ValueError("댓글에 넣을 제휴 링크(affiliate_url)가 비어 있습니다.")

    overhead = 3  # "\n"(제목↔URL) + "\n\n"(URL↔고지)
    min_header = "🛒"
    if len(min_header) + overhead + len(url) + len(disclosure_text) > max_chars:
        raise ValueError(
            f"제휴 링크({len(url)}자)와 고지 문구({len(disclosure_text)}자)가 너무 길어 "
            f"Threads 댓글 제한({max_chars}자)을 넘습니다."
        )

    name = " ".join((product_name or "").split())
    header = f"🛒 {name}".strip() if name else "🛒 구매 링크"
    if len(header) + overhead + len(url) + len(disclosure_text) > max_chars:
        keep = max_chars - overhead - len(url) - len(disclosure_text) - len("🛒 ") - 1
        header = f"🛒 {name[:keep].rstrip()}…" if keep >= 2 else min_header

    return "\n".join([header, url, "", disclosure_text])
