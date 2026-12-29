"""쿠팡 파트너스 + 첫 댓글 링크 흐름 단위 테스트 (실제 HTTP/API 호출 없음).

실행:
    python -m unittest tests.test_partners -v
    (또는 python -m unittest discover -s tests -t . -v)
"""
import contextlib
import hashlib
import hmac
import io
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import ai_writer  # noqa: E402
import config  # noqa: E402
import partners_client  # noqa: E402
import partners_poster  # noqa: E402
import threads_client  # noqa: E402
from ai_writer import (  # noqa: E402
    PARTNERS_CTA,
    PARTNERS_DISCLOSURE,
    AiWriterError,
    build_partners_reply_text,
    generate_partners_post_text,
    generate_post_text,
)
from config import PartnersSettings, load_partners_settings  # noqa: E402
from partners_client import PartnersApiError, PartnersClient  # noqa: E402
from threads_client import ThreadsClient  # noqa: E402


class FakeResponse:
    def __init__(self, payload=None, status_code=200, text=""):
        self._payload = payload
        self.status_code = status_code
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def gemini_response(text):
    return FakeResponse(
        {"candidates": [{"content": {"parts": [{"text": text}]}}]}, status_code=200
    )


SAMPLE_PRODUCT = {
    "product_id": "123456789",
    "name": "로켓배송 무선 청소기 2026년형",
    "price": 129000,
    "image_url": "https://image6.coupangcdn.com/image/example.jpg",
    "product_url": "https://www.coupang.com/vp/products/123456789?itemId=1",
    "is_rocket": True,
    "is_free_shipping": False,
}
AFFILIATE_URL = "https://link.coupang.com/a/abc123"


class TestPartnersClientAuth(unittest.TestCase):
    def test_authorization_header_format_and_signature(self):
        client = PartnersClient("ACCESS_KEY", "SECRET_KEY")
        query = "limit=10&subId=ch1"
        path = partners_client.BEST_CATEGORIES_PATH.format(category_id=1016)
        auth = client._authorization("GET", path, query, signed_date="261223T081530Z")

        self.assertTrue(
            auth.startswith("CEA algorithm=HmacSHA256, access-key=ACCESS_KEY, signed-date=261223T081530Z, signature=")
        )
        message = "261223T081530Z" + "GET" + path + query
        expected_sig = hmac.new(
            b"SECRET_KEY", message.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        self.assertTrue(auth.endswith("signature=" + expected_sig))

    def test_authorization_uses_utc_yyMMddTHHmmssZ(self):
        client = PartnersClient("AK", "SK")
        auth = client._authorization("GET", "/v2/test", "")
        # signed-date=YYMMDDTHHMMSSZ (13자)
        signed_date = auth.split("signed-date=")[1].split(",")[0]
        self.assertRegex(signed_date, r"^\d{6}T\d{6}Z$")

    @mock.patch("partners_client.requests.request")
    def test_get_best_products_request_and_parse(self, mock_request):
        mock_request.return_value = FakeResponse(
            {
                "rCode": "0",
                "rMessage": "",
                "data": [
                    {
                        "productId": 123456789,
                        "productName": "로켓배송 무선 청소기 2026년형",
                        "productPrice": 129000,
                        "productImage": "http://image6.coupangcdn.com/image/example.jpg",
                        "productUrl": "https://www.coupang.com/vp/products/123456789",
                        "isRocket": True,
                        "isFreeShipping": False,
                    }
                ],
            }
        )
        client = PartnersClient("AK", "SK")
        products = client.get_best_products(1016, limit=5, sub_id="ch1")

        self.assertEqual(len(products), 1)
        self.assertEqual(products[0]["name"], "로켓배송 무선 청소기 2026년형")
        self.assertEqual(products[0]["price"], 129000)
        self.assertEqual(
            products[0]["image_url"], "https://image6.coupangcdn.com/image/example.jpg"
        )
        self.assertTrue(products[0]["is_rocket"])

        args, kwargs = mock_request.call_args
        method, url = args[0], args[1]
        self.assertEqual(method, "GET")
        self.assertEqual(
            url,
            "https://api-gateway.coupang.com/v2/providers/affiliate_open_api/apis/openapi/"
            "v2/products/bestcategories/1016?limit=5&subId=ch1",
        )
        # 서명은 실제 전송한 query 문자열로 계산되어야 한다
        path, _, query = url.replace(partners_client.BASE_URL, "").partition("?")
        auth_header = kwargs["headers"]["Authorization"]
        signed_date = auth_header.split("signed-date=")[1].split(",")[0]
        expected_sig = hmac.new(
            b"SK", (signed_date + "GET" + path + query).encode("utf-8"), hashlib.sha256
        ).hexdigest()
        self.assertIn("signature=" + expected_sig, auth_header)
        self.assertIn("access-key=AK", auth_header)

    @mock.patch("partners_client.requests.request")
    def test_search_products_handles_productdata_dict(self, mock_request):
        mock_request.return_value = FakeResponse(
            {
                "rCode": "0",
                "data": {
                    "productData": [
                        {
                            "productId": 1,
                            "productName": "테스트 상품",
                            "productPrice": "9,900원",
                            "productImage": "https://img.example/1.jpg",
                            "productUrl": "https://www.coupang.com/vp/products/1",
                        }
                    ]
                },
            }
        )
        client = PartnersClient("AK", "SK")
        products = client.search_products("무선 청소기", limit=3)

        self.assertEqual(products[0]["name"], "테스트 상품")
        self.assertEqual(products[0]["price"], 9900)
        method, url = mock_request.call_args[0][0], mock_request.call_args[0][1]
        self.assertEqual(method, "GET")
        self.assertIn(
            "/v2/providers/affiliate_open_api/apis/openapi/v1/products/search?", url
        )
        self.assertIn("limit=3", url)
        self.assertIn("keyword=", url)

    @mock.patch("partners_client.requests.request")
    def test_create_deeplinks_posts_body_and_parses(self, mock_request):
        mock_request.return_value = FakeResponse(
            {
                "rCode": "0",
                "data": [
                    {
                        "originalUrl": "https://www.coupang.com/vp/products/1",
                        "shortenUrl": "https://link.coupang.com/a/abc123",
                        "landingUrl": "https://www.coupang.com/vp/products/1?lptag=x",
                    }
                ],
            }
        )
        client = PartnersClient("AK", "SK")
        links = client.create_deeplinks(
            ["https://www.coupang.com/vp/products/1"], sub_id="ch1"
        )

        self.assertEqual(links[0]["shorten_url"], "https://link.coupang.com/a/abc123")
        args, kwargs = mock_request.call_args
        self.assertEqual(args[0], "POST")
        self.assertEqual(
            args[1],
            "https://api-gateway.coupang.com/v2/providers/affiliate_open_api/apis/openapi/v1/deeplink",
        )
        self.assertEqual(
            kwargs["json"],
            {
                "coupangUrls": ["https://www.coupang.com/vp/products/1"],
                "subId": "ch1",
            },
        )

    @mock.patch("partners_client.requests.request")
    def test_r_code_error_raises(self, mock_request):
        mock_request.return_value = FakeResponse(
            {"rCode": "400", "rMessage": "invalid access key"}
        )
        client = PartnersClient("AK", "SK")
        with self.assertRaises(PartnersApiError):
            client.get_best_products(1016)

    @mock.patch("partners_client.requests.request")
    def test_empty_urls_makes_no_request(self, mock_request):
        client = PartnersClient("AK", "SK")
        self.assertEqual(client.create_deeplinks([]), [])
        mock_request.assert_not_called()


class TestThreadsClientReply(unittest.TestCase):
    def setUp(self):
        self.post_patcher = mock.patch("threads_client.requests.post")
        self.get_patcher = mock.patch("threads_client.requests.get")
        self.sleep_patcher = mock.patch("threads_client.time.sleep")
        self.mock_post = self.post_patcher.start()
        self.mock_get = self.get_patcher.start()
        self.mock_sleep = self.sleep_patcher.start()
        self.addCleanup(self.post_patcher.stop)
        self.addCleanup(self.get_patcher.stop)
        self.addCleanup(self.sleep_patcher.stop)
        # /me(토큰 검증)는 id, 컨테이너 상태 확인은 status=FINISHED 를 돌려준다
        self.mock_get.side_effect = self._get_side_effect

    def _get_side_effect(self, url, *args, **kwargs):
        if str(url).endswith("/me"):
            return FakeResponse({"id": "1"})
        return FakeResponse({"status": "FINISHED"})

    def _publish_responses(self, post_id="POST1"):
        return [
            FakeResponse({"id": "CREATION1"}),
            FakeResponse({"id": post_id}),
        ]

    def test_publish_post_backward_compatible_payload(self):
        self.mock_post.side_effect = self._publish_responses()
        client = ThreadsClient("999", "token")
        post_id = client.publish_post("본문 텍스트")

        self.assertEqual(post_id, "POST1")
        first_args, first_kwargs = self.mock_post.call_args_list[0]
        self.assertEqual(
            first_args[0], f"{threads_client.GRAPH_BASE}/999/threads"
        )
        data = first_kwargs["data"]
        self.assertEqual(data["media_type"], "TEXT")
        self.assertEqual(data["text"], "본문 텍스트")
        self.assertNotIn("reply_to_id", data)
        self.assertNotIn("image_url", data)
        self.assertEqual(data["access_token"], "token")
        # 컨테이너가 곧바로 FINISHED 이면 추가 대기 없이 발행한다
        self.mock_sleep.assert_not_called()

    def test_publish_post_with_reply_to_id_includes_field(self):
        self.mock_post.side_effect = self._publish_responses("REPLY1")
        client = ThreadsClient("999", "token")
        reply_id = client.publish_post("댓글 텍스트", reply_to_id="PARENT1")

        self.assertEqual(reply_id, "REPLY1")
        data = self.mock_post.call_args_list[0][1]["data"]
        self.assertEqual(data["reply_to_id"], "PARENT1")
        self.assertEqual(data["media_type"], "TEXT")

    def test_publish_reply_sends_reply_to_id(self):
        self.mock_post.side_effect = self._publish_responses("REPLY2")
        client = ThreadsClient("999", "token")
        reply_id = client.publish_reply("PARENT9", "첫 댓글 링크")

        self.assertEqual(reply_id, "REPLY2")
        data = self.mock_post.call_args_list[0][1]["data"]
        self.assertEqual(data["reply_to_id"], "PARENT9")
        self.assertEqual(data["text"], "첫 댓글 링크")
        self.assertEqual(data["media_type"], "TEXT")
        # 발행 단계에는 생성된 컨테이너 ID 사용
        publish_data = self.mock_post.call_args_list[1][1]["data"]
        self.assertEqual(publish_data["creation_id"], "CREATION1")

    def test_image_post_polls_container_until_finished(self):
        def get_status(url, *args, **kwargs):
            if str(url).endswith("/me"):
                return FakeResponse({"id": "1"})
            if str(url).endswith("/CREATION1"):
                # 첫 두 번은 처리 중, 세 번째에 완료
                statuses = getattr(self, "_status_calls", 0) + 1
                self._status_calls = statuses
                if statuses < 3:
                    return FakeResponse({"status": "IN_PROGRESS"})
                return FakeResponse({"status": "FINISHED"})
            return FakeResponse({})

        self.mock_get.side_effect = get_status
        self.mock_post.side_effect = self._publish_responses()
        client = ThreadsClient("999", "token")
        client.publish_post("본문", image_url="https://img.example/1.jpg")
        data = self.mock_post.call_args_list[0][1]["data"]
        self.assertEqual(data["media_type"], "IMAGE")
        self.assertEqual(data["image_url"], "https://img.example/1.jpg")
        # IN_PROGRESS 였던 두 번만 5초씩 대기
        self.assertEqual(self.mock_sleep.call_count, 2)
        for c in self.mock_sleep.call_args_list:
            self.assertEqual(c, mock.call(5))

    def test_container_error_raises(self):
        def get_status(url, *args, **kwargs):
            if str(url).endswith("/me"):
                return FakeResponse({"id": "1"})
            return FakeResponse({"status": "ERROR", "error_message": "boom"})

        self.mock_get.side_effect = get_status
        self.mock_post.side_effect = self._publish_responses()
        client = ThreadsClient("999", "token")
        with self.assertRaises(threads_client.ThreadsApiError):
            client.publish_post("본문")

    def test_token_validated_once_per_client(self):
        self.mock_post.side_effect = self._publish_responses() + self._publish_responses("R1")
        client = ThreadsClient("999", "token")
        client.publish_post("본문")
        client.publish_reply("POST1", "댓글")
        me_calls = [
            c for c in self.mock_get.call_args_list if str(c[0][0]).endswith("/me")
        ]
        self.assertEqual(len(me_calls), 1)


class TestAiWriterPartners(unittest.TestCase):
    def setUp(self):
        self.post_patcher = mock.patch("ai_writer.requests.post")
        self.mock_post = self.post_patcher.start()
        self.addCleanup(self.post_patcher.stop)

    def test_generate_partners_post_text_strips_urls_and_adds_footer(self):
        ai_text = (
            "이 청소기 진짜 가벼워요! https://www.coupang.com/vp/products/1 "
            "한 손으로 들고 다니기 딱이에요. coupang.com 에서 확인하세요. "
            "우리 집 강아지 털도 잘 빨려요 🐶 #무선청소기 #살림템"
        )
        self.mock_post.return_value = gemini_response(ai_text)

        text, image_url = generate_partners_post_text(
            SAMPLE_PRODUCT, api_key="GEMINI_KEY", model="gemini-2.0-flash", style="친근한 말투"
        )

        self.assertEqual(image_url, SAMPLE_PRODUCT["image_url"])
        self.assertNotIn("http", text)
        self.assertNotIn("coupang.com", text)
        self.assertNotIn("www.", text)
        self.assertIn(PARTNERS_CTA, text)
        self.assertIn("제휴 링크 포함", text)
        self.assertLessEqual(len(text), 450)
        self.assertTrue(text.endswith("(쿠팡 파트너스 제휴 링크 포함)"))

    def test_generate_partners_post_text_truncates_long_output(self):
        self.mock_post.return_value = gemini_response("가" * 2000)
        text, _ = generate_partners_post_text(
            SAMPLE_PRODUCT, api_key="GEMINI_KEY", model="gemini-2.0-flash", style="친근한 말투"
        )
        self.assertLessEqual(len(text), 450)
        self.assertIn(PARTNERS_CTA, text)

    def test_generate_partners_post_text_prompt_has_product_info(self):
        self.mock_post.return_value = gemini_response("짧은 소개")
        generate_partners_post_text(
            SAMPLE_PRODUCT, api_key="GEMINI_KEY", model="gemini-2.0-flash", style="친근한 말투"
        )
        prompt = self.mock_post.call_args[1]["json"]["contents"][0]["parts"][0]["text"]
        self.assertIn("로켓배송 무선 청소기 2026년형", prompt)
        self.assertIn("129,000원", prompt)
        self.assertIn("로켓배송", prompt)
        self.assertIn("URL", prompt)

    def test_generate_post_text_backward_compatible(self):
        self.mock_post.return_value = gemini_response("판매 상품 소개글")
        wing_product = {
            "displayProductName": "내 판매 상품",
            "brand": "데이터시스",
            "items": [
                {
                    "salePrice": 15000,
                    "originalPrice": 20000,
                    "itemName": "기본 옵션",
                    "images": [
                        {
                            "imageType": "REPRESENTATION",
                            "vendorPath": "http://img.example/main.jpg",
                        }
                    ],
                }
            ],
        }
        text, image_url = generate_post_text(
            wing_product, api_key="GEMINI_KEY", model="gemini-2.0-flash", style="친근한 말투"
        )
        self.assertEqual(text, "판매 상품 소개글")
        self.assertEqual(image_url, "https://img.example/main.jpg")

    def test_build_partners_reply_text_contains_link_and_disclosure(self):
        reply = build_partners_reply_text(
            "로켓배송 무선 청소기 2026년형", AFFILIATE_URL
        )
        self.assertIn(AFFILIATE_URL, reply)
        self.assertIn(PARTNERS_DISCLOSURE, reply)
        self.assertTrue(reply.startswith("🛒 "))
        self.assertLessEqual(len(reply), 480)
        lines = reply.split("\n")
        self.assertEqual(lines[1], AFFILIATE_URL)
        self.assertEqual(lines[-1], PARTNERS_DISCLOSURE)
        self.assertEqual(
            PARTNERS_DISCLOSURE,
            "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.",
        )

    def test_build_partners_reply_text_clips_long_name_only(self):
        long_name = "초특가 " + "엄청나게긴상품이름" * 60
        reply = build_partners_reply_text(long_name, AFFILIATE_URL)
        self.assertLessEqual(len(reply), 480)
        self.assertIn(AFFILIATE_URL, reply)
        self.assertIn(PARTNERS_DISCLOSURE, reply)
        self.assertIn("…", reply.split("\n")[0])

    def test_build_partners_reply_text_requires_url(self):
        with self.assertRaises(ValueError):
            build_partners_reply_text("상품", "")

    def test_build_partners_reply_text_raises_when_url_and_disclosure_too_long(self):
        with self.assertRaises(ValueError):
            build_partners_reply_text("상품", "https://link.coupang.com/" + "a" * 500)

    def test_footer_too_long_raises_ai_writer_error(self):
        self.mock_post.return_value = gemini_response("본문")
        with self.assertRaises(AiWriterError):
            generate_partners_post_text(
                SAMPLE_PRODUCT,
                api_key="K",
                model="m",
                style="s",
                max_chars=100,
                footer="가" * 90,
            )


class TestConfigPartners(unittest.TestCase):
    BASE_ENV = {
        "COUPANG_PARTNERS_ACCESS_KEY": "PAK",
        "COUPANG_PARTNERS_SECRET_KEY": "PSK",
        "THREADS_USER_ID": "111",
        "THREADS_ACCESS_TOKEN": "TTOKEN",
        "GEMINI_API_KEY": "GKEY",
    }

    def test_load_partners_settings_defaults(self):
        with mock.patch.dict(os.environ, self.BASE_ENV, clear=True):
            s = load_partners_settings()
        self.assertEqual(s.access_key, "PAK")
        self.assertEqual(s.secret_key, "PSK")
        self.assertEqual(s.sub_id, "")
        self.assertEqual(s.category_id, "")
        self.assertEqual(s.reply_delay_sec, 5.0)
        self.assertEqual(s.threads_user_id, "111")
        self.assertEqual(s.threads_access_token, "TTOKEN")
        self.assertEqual(s.gemini_api_key, "GKEY")
        self.assertEqual(s.gemini_model, "gemini-2.0-flash")

    def test_load_partners_settings_reads_optional_values(self):
        env = dict(self.BASE_ENV)
        env.update(
            {
                "COUPANG_PARTNERS_SUB_ID": "mychannel",
                "COUPANG_PARTNERS_CATEGORY_ID": "1016",
                "COUPANG_PARTNERS_REPLY_DELAY_SEC": "2.5",
            }
        )
        with mock.patch.dict(os.environ, env, clear=True):
            s = load_partners_settings()
        self.assertEqual(s.sub_id, "mychannel")
        self.assertEqual(s.category_id, "1016")
        self.assertEqual(s.reply_delay_sec, 2.5)

    def test_load_partners_settings_missing_keys_exits(self):
        with mock.patch.dict(os.environ, {"THREADS_USER_ID": "111"}, clear=True):
            with self.assertRaises(SystemExit) as ctx:
                load_partners_settings()
        self.assertIn("COUPANG_PARTNERS_ACCESS_KEY", str(ctx.exception))
        self.assertIn("COUPANG_PARTNERS_SECRET_KEY", str(ctx.exception))

    def test_load_settings_for_wing_unchanged(self):
        env = {
            "COUPANG_VENDOR_ID": "A0001",
            "COUPANG_ACCESS_KEY": "AK",
            "COUPANG_SECRET_KEY": "SK",
            "THREADS_USER_ID": "111",
            "THREADS_ACCESS_TOKEN": "TT",
            "GEMINI_API_KEY": "GK",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            s = config.load_settings()
        self.assertEqual(s.coupang_vendor_id, "A0001")


class TestPartnersPoster(unittest.TestCase):
    def _settings(self, **overrides):
        kwargs = dict(
            access_key="PAK",
            secret_key="PSK",
            gemini_api_key="GKEY",
            threads_user_id="111",
            threads_access_token="TTOKEN",
        )
        kwargs.update(overrides)
        return PartnersSettings(**kwargs)

    def test_pick_product_index_and_random(self):
        products = [{"name": "A"}, {"name": "B"}]
        self.assertEqual(partners_poster.pick_product(products, 1), {"name": "B"})
        with mock.patch("partners_poster.random.choice", return_value={"name": "A"}):
            self.assertEqual(partners_poster.pick_product(products), {"name": "A"})
        with self.assertRaises(SystemExit):
            partners_poster.pick_product([])
        with self.assertRaises(SystemExit):
            partners_poster.pick_product(products, 5)

    def test_ensure_affiliate_link_uses_shorten_url(self):
        client = mock.MagicMock()
        client.create_deeplink.return_value = {
            "original_url": SAMPLE_PRODUCT["product_url"],
            "shorten_url": AFFILIATE_URL,
            "landing_url": "https://www.coupang.com/vp/products/123456789",
        }
        link, ok = partners_poster.ensure_affiliate_link(
            client, SAMPLE_PRODUCT["product_url"], "ch1"
        )
        self.assertEqual(link, AFFILIATE_URL)
        self.assertTrue(ok)
        client.create_deeplink.assert_called_once_with(
            SAMPLE_PRODUCT["product_url"], sub_id="ch1"
        )

    def test_ensure_affiliate_link_returns_false_when_empty(self):
        client = mock.MagicMock()
        client.create_deeplink.return_value = None
        link, ok = partners_poster.ensure_affiliate_link(client, "https://www.coupang.com/vp/products/1", "")
        self.assertEqual(link, "https://www.coupang.com/vp/products/1")
        self.assertFalse(ok)

    def test_main_dry_run_previews_without_publishing(self):
        mock_client = mock.MagicMock()
        mock_client.get_best_products.return_value = [SAMPLE_PRODUCT]
        mock_client.create_deeplink.return_value = {
            "shorten_url": AFFILIATE_URL,
            "landing_url": "",
        }
        buf = io.StringIO()
        argv = [
            "partners_poster.py",
            "--category-id",
            "1016",
            "--limit",
            "3",
            "--pick-index",
            "0",
            "--sub-id",
            "ch1",
            "--dry-run",
        ]
        with mock.patch.object(sys, "argv", argv), mock.patch(
            "partners_poster.load_partners_settings", return_value=self._settings()
        ), mock.patch(
            "partners_poster.PartnersClient", return_value=mock_client
        ) as client_cls, mock.patch(
            "partners_poster.ThreadsClient"
        ) as threads_cls, mock.patch(
            "ai_writer.requests.post", return_value=gemini_response("가벼운 청소기 추천!")
        ), contextlib.redirect_stdout(buf):
            partners_poster.main()

        out = buf.getvalue()
        self.assertIn("[미리보기] 본문", out)
        self.assertIn("[미리보기] 첫 댓글", out)
        self.assertIn(PARTNERS_CTA, out)
        self.assertIn(AFFILIATE_URL, out)
        self.assertIn(PARTNERS_DISCLOSURE, out)
        self.assertIn("[DRY-RUN]", out)
        self.assertNotIn("[Threads] 본문 발행", out)
        client_cls.assert_called_once_with("PAK", "PSK")
        mock_client.get_best_products.assert_called_once_with(1016, limit=3, sub_id="ch1")
        threads_cls.assert_not_called()

    def test_main_publishes_body_then_first_reply(self):
        mock_client = mock.MagicMock()
        mock_client.search_products.return_value = [SAMPLE_PRODUCT]
        mock_client.create_deeplink.return_value = {
            "shorten_url": AFFILIATE_URL,
            "landing_url": "",
        }
        mock_threads = mock.MagicMock()
        mock_threads.publish_post.return_value = "POST1"
        mock_threads.publish_reply.return_value = "REPLY1"
        buf = io.StringIO()
        argv = [
            "partners_poster.py",
            "--keyword",
            "무선 청소기",
            "--no-reply-wait",
            "--pick-index",
            "0",
        ]
        with mock.patch.object(sys, "argv", argv), mock.patch(
            "partners_poster.load_partners_settings", return_value=self._settings()
        ), mock.patch(
            "partners_poster.PartnersClient", return_value=mock_client
        ), mock.patch(
            "partners_poster.ThreadsClient", return_value=mock_threads
        ), mock.patch(
            "partners_poster.time.sleep"
        ) as sleep_mock, mock.patch(
            "ai_writer.requests.post", return_value=gemini_response("가벼운 청소기 추천!")
        ), contextlib.redirect_stdout(buf):
            partners_poster.main()

        out = buf.getvalue()
        mock_client.search_products.assert_called_once_with(
            "무선 청소기", limit=10, sub_id=""
        )
        self.assertEqual(mock_threads.publish_post.call_count, 1)
        post_args = mock_threads.publish_post.call_args[0]
        main_text, main_image = post_args[0], post_args[1]
        self.assertEqual(main_image, SAMPLE_PRODUCT["image_url"])
        self.assertIn(PARTNERS_CTA, main_text)
        self.assertNotIn("http", main_text)
        self.assertNotIn(AFFILIATE_URL, main_text)

        mock_threads.publish_reply.assert_called_once()
        reply_args = mock_threads.publish_reply.call_args[0]
        self.assertEqual(reply_args[0], "POST1")
        self.assertIn(AFFILIATE_URL, reply_args[1])
        self.assertIn(PARTNERS_DISCLOSURE, reply_args[1])
        self.assertLessEqual(len(reply_args[1]), 480)
        self.assertLessEqual(len(main_text), 450)
        sleep_mock.assert_not_called()  # --no-reply-wait
        self.assertIn("reply_id=REPLY1", out)

    def test_main_waits_reply_delay_before_first_reply(self):
        mock_client = mock.MagicMock()
        mock_client.get_best_products.return_value = [SAMPLE_PRODUCT]
        mock_client.create_deeplink.return_value = {
            "shorten_url": AFFILIATE_URL,
            "landing_url": "",
        }
        mock_threads = mock.MagicMock()
        mock_threads.publish_post.return_value = "POST1"
        mock_threads.publish_reply.return_value = "REPLY1"
        buf = io.StringIO()
        argv = ["partners_poster.py", "--category-id", "1016", "--pick-index", "0"]
        with mock.patch.object(sys, "argv", argv), mock.patch(
            "partners_poster.load_partners_settings",
            return_value=self._settings(reply_delay_sec=3.0),
        ), mock.patch(
            "partners_poster.PartnersClient", return_value=mock_client
        ), mock.patch(
            "partners_poster.ThreadsClient", return_value=mock_threads
        ), mock.patch(
            "partners_poster.time.sleep"
        ) as sleep_mock, mock.patch(
            "ai_writer.requests.post", return_value=gemini_response("좋아요")
        ), contextlib.redirect_stdout(buf):
            partners_poster.main()
        sleep_mock.assert_called_once_with(3.0)
        mock_threads.publish_reply.assert_called_once()

    def test_main_url_mode_aborts_when_deeplink_fails(self):
        mock_client = mock.MagicMock()
        mock_client.create_deeplink.side_effect = PartnersApiError("bad key")
        argv = ["partners_poster.py", "--url", SAMPLE_PRODUCT["product_url"], "--dry-run"]
        with mock.patch.object(sys, "argv", argv), mock.patch(
            "partners_poster.load_partners_settings", return_value=self._settings()
        ), mock.patch(
            "partners_poster.PartnersClient", return_value=mock_client
        ), mock.patch(
            "partners_poster.fetch_product_meta_from_url",
            return_value={"og:title": "로켓배송 무선 청소기 2026년형 | 쿠팡", "og:image": "https://img.example/1.jpg"},
        ), mock.patch(
            "partners_poster.ThreadsClient"
        ) as threads_cls, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                partners_poster.main()
        self.assertIn("딥링크", str(ctx.exception))
        threads_cls.assert_not_called()

    def test_main_requires_selection_option(self):
        argv = ["partners_poster.py", "--dry-run"]
        with mock.patch.object(sys, "argv", argv), mock.patch(
            "partners_poster.load_partners_settings", return_value=self._settings()
        ):
            with self.assertRaises(SystemExit) as ctx:
                partners_poster.main()
        self.assertIn("상품 선택 옵션", str(ctx.exception))

    def test_main_uses_env_category_when_no_flag(self):
        mock_client = mock.MagicMock()
        mock_client.get_best_products.return_value = [SAMPLE_PRODUCT]
        mock_client.create_deeplink.return_value = {
            "shorten_url": AFFILIATE_URL,
            "landing_url": "",
        }
        buf = io.StringIO()
        argv = ["partners_poster.py", "--dry-run", "--pick-index", "0"]
        with mock.patch.object(sys, "argv", argv), mock.patch(
            "partners_poster.load_partners_settings",
            return_value=self._settings(category_id="1012"),
        ), mock.patch(
            "partners_poster.PartnersClient", return_value=mock_client
        ), mock.patch(
            "ai_writer.requests.post", return_value=gemini_response("식품 소개")
        ), contextlib.redirect_stdout(buf):
            partners_poster.main()
        mock_client.get_best_products.assert_called_once_with(1012, limit=10, sub_id="")

    def test_clean_page_title(self):
        self.assertEqual(
            partners_poster._clean_page_title("로켓배송 무선 청소기 2026년형 | 쿠팡"), "로켓배송 무선 청소기 2026년형"
        )
        self.assertEqual(
            partners_poster._clean_page_title("로켓배송 무선 청소기 : 쿠팡!"), "로켓배송 무선 청소기"
        )


if __name__ == "__main__":
    unittest.main()
