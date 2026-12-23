"""
쿠팡 파트너스 OPEN API 클라이언트

인증: HMAC-SHA256 서명 (쿠팡 공식 문서의 CEA 방식)
  Authorization: CEA algorithm=HmacSHA256, access-key=..., signed-date=..., signature=...
  message = signed-date(UTC, yyMMdd'T'HHmmss'Z') + HTTP method + path + query

API 키는 partners.coupang.com → 도움말 → Open API 에서 발급하며,
.env 의 COUPANG_PARTNERS_ACCESS_KEY / COUPANG_PARTNERS_SECRET_KEY 로만 읽습니다.
(코드에 키를 직접 적지 마세요.)
"""
import hashlib
import hmac
from datetime import datetime, timezone
from urllib.parse import urlencode

import requests

BASE_URL = "https://api-gateway.coupang.com"
BEST_CATEGORIES_PATH = (
    "/v2/providers/affiliate_open_api/apis/openapi/v2/products/bestcategories/{category_id}"
)
SEARCH_PATH = "/v2/providers/affiliate_open_api/apis/openapi/v1/products/search"
DEEPLINK_PATH = "/v2/providers/affiliate_open_api/apis/openapi/v1/deeplink"

# 딥링크 API 는 한 번에 최대 50개 URL 까지 변환할 수 있습니다.
DEEPLINK_MAX_URLS = 50


class PartnersApiError(RuntimeError):
    pass


class PartnersClient:
    def __init__(self, access_key: str, secret_key: str):
        self.access_key = access_key
        self.secret_key = secret_key

    # ── 인증 ──────────────────────────────────────────

    def _authorization(
        self,
        method: str,
        path: str,
        query: str = "",
        signed_date: "str | None" = None,
    ) -> str:
        """CEA HMAC-SHA256 Authorization 헤더 값을 만듭니다.

        signed_date: UTC 기준 yyMMdd'T'HHmmss'Z' (기본: 현재 시각)
        """
        if signed_date is None:
            signed_date = datetime.now(timezone.utc).strftime("%y%m%dT%H%M%SZ")
        message = signed_date + method.upper() + path + query
        signature = hmac.new(
            self.secret_key.encode("utf-8"),
            message.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return (
            f"CEA algorithm=HmacSHA256, access-key={self.access_key}, "
            f"signed-date={signed_date}, signature={signature}"
        )

    def _request(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        json_body: dict | None = None,
    ) -> dict:
        query = urlencode(params or {})
        headers = {
            "Authorization": self._authorization(method, path, query),
            "Content-Type": "application/json;charset=UTF-8",
        }
        url = BASE_URL + path + (f"?{query}" if query else "")
        try:
            resp = requests.request(
                method, url, headers=headers, json=json_body, timeout=30
            )
        except requests.RequestException as e:
            raise PartnersApiError(f"쿠팡 파트너스 API 요청 실패: {e}")
        try:
            body = resp.json()
        except ValueError:
            raise PartnersApiError(
                f"쿠팡 파트너스 API 응답 파싱 실패 (HTTP {resp.status_code})"
            )
        if not isinstance(body, dict):
            raise PartnersApiError(f"쿠팡 파트너스 API 응답 형식 오류: {body}")
        # 파트너스 API 는 HTTP 200 이어도 rCode 가 "0" 이 아니면 오류입니다.
        r_code = body.get("rCode")
        if resp.status_code != 200 or (r_code is not None and str(r_code) != "0"):
            raise PartnersApiError(
                f"쿠팡 파트너스 API 오류 (HTTP {resp.status_code}): "
                f"rCode={r_code}, rMessage={body.get('rMessage') or body.get('message')}"
            )
        return body

    # ── 상품 조회 ──────────────────────────────────────

    def get_best_products(
        self, category_id: int, limit: int = 10, sub_id: str = ""
    ) -> list[dict]:
        """카테고리별 베스트 상품 조회.

        category_id 예: 1001 여성패션, 1010 뷰티, 1012 식품, 1013 주방용품,
        1014 생활용품, 1015 홈인테리어, 1016 가전디지털, 1017 스포츠/레저, 1029 반려동물용품
        """
        params: dict = {"limit": limit}
        if sub_id:
            params["subId"] = sub_id
        path = BEST_CATEGORIES_PATH.format(category_id=category_id)
        body = self._request("GET", path, params=params)
        return [self._normalize_product(p) for p in self._extract_products(body)]

    def search_products(
        self, keyword: str, limit: int = 10, sub_id: str = ""
    ) -> list[dict]:
        """키워드로 상품 검색 (최대 10개)."""
        params: dict = {"keyword": keyword, "limit": limit}
        if sub_id:
            params["subId"] = sub_id
        body = self._request("GET", SEARCH_PATH, params=params)
        return [self._normalize_product(p) for p in self._extract_products(body)]

    # ── 딥링크(제휴 링크) ───────────────────────────────

    def create_deeplinks(self, urls: list[str], sub_id: str = "") -> list[dict]:
        """쿠팡 상품 URL 목록을 파트너스 추적 딥링크로 변환합니다.

        반환: [{"original_url", "shorten_url", "landing_url"}, ...]
        - shorten_url: link.coupang.com 형태의 짧은 제휴 링크 (게시글에 사용)
        """
        urls = [u for u in (urls or []) if u]
        if not urls:
            return []
        if len(urls) > DEEPLINK_MAX_URLS:
            raise PartnersApiError(
                f"딥링크는 한 번에 최대 {DEEPLINK_MAX_URLS}개까지 변환할 수 있습니다. (요청: {len(urls)}개)"
            )
        payload: dict = {"coupangUrls": list(urls)}
        if sub_id:
            payload["subId"] = sub_id
        body = self._request("POST", DEEPLINK_PATH, json_body=payload)
        links: list[dict] = []
        for item in body.get("data") or []:
            if not isinstance(item, dict):
                continue
            links.append(
                {
                    "original_url": item.get("originalUrl") or "",
                    "shorten_url": item.get("shortenUrl") or "",
                    "landing_url": item.get("landingUrl") or "",
                }
            )
        return links

    def create_deeplink(self, url: str, sub_id: str = "") -> "dict | None":
        """URL 1개를 딥링크로 변환해 첫 결과를 반환합니다. (없으면 None)"""
        links = self.create_deeplinks([url], sub_id=sub_id)
        return links[0] if links else None

    # ── 응답 파싱 ──────────────────────────────────────

    @staticmethod
    def _extract_products(body: dict) -> list[dict]:
        """응답에서 상품 목록을 꺼냅니다.

        베스트 상품은 data 가 바로 리스트, 검색은 data.productData 리스트인
        버전이 있어 둘 다 처리합니다.
        """
        data = body.get("data")
        if isinstance(data, list):
            return [p for p in data if isinstance(p, dict)]
        if isinstance(data, dict):
            for key in ("productData", "products", "content"):
                items = data.get(key)
                if isinstance(items, list):
                    return [p for p in items if isinstance(p, dict)]
        return []

    @staticmethod
    def _normalize_product(raw: dict) -> dict:
        price = raw.get("productPrice")
        try:
            price = int(str(price).replace(",", "").replace("원", "")) if price not in (None, "") else None
        except (TypeError, ValueError):
            price = None
        image_url = raw.get("productImage") or ""
        if image_url.startswith("http://"):
            image_url = "https://" + image_url[len("http://"):]
        return {
            "product_id": str(raw.get("productId") or ""),
            "name": (raw.get("productName") or "").strip(),
            "price": price,
            "image_url": image_url,
            "product_url": raw.get("productUrl") or "",
            "is_rocket": bool(raw.get("isRocket")),
            "is_free_shipping": bool(raw.get("isFreeShipping")),
        }
