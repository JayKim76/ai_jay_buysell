# 쿠팡 상품 → 스레드 자동 포스팅 프로그램

쿠팡에서 판매 중인 상품 중 하나를 **랜덤으로 선정**하고,
Gemini AI가 소개글을 자동 생성한 뒤, **스레드에 이미지와 함께 업로드**합니다.

## 동작 흐름

1. 쿠팡 Wing 오픈 API(HMAC 서명)로 판매 중인 상품 목록 조회 → 1개 랜덤 선정
2. 상품 상세 조회 (상품명, 브랜드, 가격, 대표 이미지)
3. Gemini API로 스레드 소개글 자동 생성 (스타일은 `.env`의 `POST_STYLE`로 조정)
4. Threads API로 발행 (컨테이너 생성 → 30초 대기 → 발행)

## 준비물

### 1. 쿠팡 Wing 오픈 API 키
- 쿠팡 Wing 로그인 → **API 연동** 메뉴에서 Access Key / Secret Key 발급
- 업체코드(Vendor ID)는 `A`로 시작 (Wing 로그인 시 확인 가능)
- `.env`의 `COUPANG_VENDOR_ID`, `COUPANG_ACCESS_KEY`, `COUPANG_SECRET_KEY`에 입력

### 2. Threads API
- [Meta 개발자](https://developers.facebook.com)에서 앱 생성 → **Threads use case** 추가
- 권한: `threads_basic`, `threads_content_publish`
- OAuth로 **장기 액세스 토큰**(60일 유효) 발급
- `THREADS_USER_ID`: 숫자 형태의 Threads 사용자 ID (`@핸들`이 아님)
  - `GET https://graph.threads.net/v1.0/me?fields=id&access_token=토큰` 으로 확인 가능
- 토큰이 만료되면 프로그램이 자동으로 갱신을 시도합니다

### 3. Gemini API 키
- [Google AI Studio](https://aistudio.google.com)에서 발급 (무료)

## 설치 및 실행

```bash
cd threads-coupang-poster
pip install -r requirements.txt

# .env 작성
cp .env.example .env
# → .env 파일을 열어 키 입력

# 미리보기 (발행 없이 상품 선정 + 소개글 생성만)
python main.py --dry-run

# 특정 상품으로 테스트
python main.py --product-id 12345678 --dry-run

# 상품페이지 열림 확인 생략 (API 상태만으로 판단)
python main.py --no-page-check

# 실제 발행
python main.py
```

## 판매중 상품만 선정 (2026-10-12 추가)

스레드에 올릴 상품은 3단계 확인을 통과한 **실제 판매중 상품**만 선정됩니다.

1. **승인 상태**: 목록 조회 시 `status=APPROVED`(승인완료)만 가져옵니다
2. **판매 기간**: `saleStartedAt` ~ `saleEndedAt` 구간에 현재 시각이 포함되는지 확인
3. **상품페이지 열림**: 구매자용 URL(`vp/products/{productId}`)에 접속해
   "상품을 찾을 수 없습니다" 페이지가 뜨면 제외 (판매중지/삭제된 상품 차단)

후보가 확인을 통과하지 못하면 다음 후보로 넘어가며 (최대 10개),
모두 실패하면 발행하지 않고 종료됩니다.
`--product-id`로 지정한 상품이 판매중이 아니면 실제 발행 모드에서는 중단됩니다
(`--dry-run`에서는 경고만 표시).

> 참고: 페이지 확인이 네트워크 문제로 판단 불가하면 경고를 남기고 진행합니다
> (fail-open). 쿠팡 접근이 차단되는 환경이면 `--no-page-check`를 사용하세요.

## 자동 실행 (매일 정해진 시간에 포스팅)

리눅스/macOS cron 예시 — 매일 오전 10시 실행:

```
0 10 * * * cd /path/to/threads-coupang-poster && /usr/bin/python3 main.py >> run.log 2>&1
```

> 계정 안전을 위해 하루 1~3회 이하로 운영하는 것을 권장합니다.
> (Threads API 한도: 24시간 기준 포스트 250개)

## 파일 구성

| 파일 | 역할 |
|------|------|
| `main.py` | 전체 흐름 조율 (Wing 판매 상품 랜덤 선정 → 생성 → 발행) |
| `partners_poster.py` | 쿠팡 파트너스 상품 → 본문 발행 → **첫 댓글에 제휴 링크** 발행 |
| `partners_client.py` | 쿠팡 파트너스 OPEN API (HMAC 인증, 베스트/검색/딥링크) |
| `product_uploader.py` | 쿠팡 상품 원클릭 등록 CLI |
| `product_example.json` | 상품등록용 JSON 예제 |
| `config.py` | `.env` 로드 및 검증 (Wing 설정 + 파트너스 설정 + 판매자 배송/반품 프로필) |
| `coupang_client.py` | 쿠팡 Wing API (HMAC 인증, 상품 조회/등록/승인, 카테고리 추천) |
| `ai_writer.py` | Gemini 소개글 생성 (Wing용 / 파트너스용 본문·첫 댓글 문구) |
| `threads_client.py` | Threads API (토큰 갱신, 2단계 발행, 댓글(`reply_to_id`) 발행) |
| `tests/test_partners.py` | 파트너스 클라이언트·첫 댓글 흐름 단위 테스트 (HTTP 목) |
| `.env.example` | 환경 변수 템플릿 |

## 쿠팡 파트너스 상품 포스팅 — 첫 댓글에 제휴 링크 (partners_poster.py)

기존 `main.py`(쿠팡 Wing에 등록한 내 판매 상품용)는 그대로 두고, **쿠팡 파트너스 OPEN API**로
상품을 골라 스레드에 소개하는 별도 실행 파일입니다.

- **본문**: 상품 소개 + `구매 링크는 첫 댓글에 남겨뒀어요 👇` CTA 와 짧은 제휴 고지 (URL 없음)
- **첫 댓글**: 파트너스 제휴 딥링크(`link.coupang.com/...`) + 공식 고지 문구
  `이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.`
- 본문은 450자, 첫 댓글은 480자 이내로 맞춰집니다 (Threads 제한 500자).
- 첫 댓글은 Threads Graph API 의 `reply_to_id` 파라미터로 본문에 답글 형식으로 달립니다.

### 필요한 `.env` 키

| 키 | 설명 |
|----|------|
| `COUPANG_PARTNERS_ACCESS_KEY` | 파트너스 OPEN API Access Key (필수) |
| `COUPANG_PARTNERS_SECRET_KEY` | 파트너스 OPEN API Secret Key (필수) |
| `COUPANG_PARTNERS_SUB_ID` | 추적 채널 ID. 파트너스에 등록한 채널이어야 정산에 반영 (선택) |
| `COUPANG_PARTNERS_CATEGORY_ID` | `--category-id` 생략 시 기본 카테고리 ID (선택, 예: `1016`) |
| `COUPANG_PARTNERS_REPLY_DELAY_SEC` | 본문 발행 후 첫 댓글까지 대기 초 (선택, 기본 5) |

Threads(`THREADS_USER_ID`, `THREADS_ACCESS_TOKEN`)와 Gemini(`GEMINI_API_KEY`)는 기존 키를 재사용합니다.
Wing 키(`COUPANG_VENDOR_ID` 등)는 필요 없습니다.

> 키는 partners.coupang.com → 도움말 → Open API 에서 발급합니다.
> `.env`에만 넣고 코드/깃에는 절대 커밋하지 마세요.

### 실행

```bash
# 미리보기 (실제 발행 없이 본문 + 첫 댓글 출력)
python partners_poster.py --category-id 1016 --dry-run

# 키워드 검색으로 상품 고르기 (최대 10개, 기본은 랜덤 선택)
python partners_poster.py --keyword "무선 청소기" --limit 5 --dry-run

# 단일 상품 URL 로 딥링크 만들기 (상품 페이지에서 제목/이미지 조회 시도)
python partners_poster.py --url "https://www.coupang.com/vp/products/123456789" --dry-run

# 실제 발행 (본문 → 5초 대기 → 첫 댓글)
python partners_poster.py --category-id 1016

# 대기 없이 바로 첫 댓글 발행 / 추적 채널 ID 지정 / 특정 인덱스 선택
python partners_poster.py --category-id 1016 --no-reply-wait --sub-id mychannel --pick-index 0
```

카테고리 ID 예: `1001` 여성패션, `1010` 뷰티, `1012` 식품, `1013` 주방용품,
`1014` 생활용품, `1015` 홈인테리어, `1016` 가전디지털, `1017` 스포츠/레저, `1029` 반려동물용품.

### 흐름

1. 상품 선정: 카테고리 베스트 / 키워드 검색 / 단일 URL (`--category-id`, `--keyword`, `--url`)
2. 제휴 딥링크 확보 (`/v1/deeplink` → `shortenUrl`, `subId` 포함)
3. Gemini 로 본문 생성 (URL 제거, CTA·짧은 제휴 고지 붙임)
4. 본문/첫 댓글 미리보기 (`--dry-run` 이면 여기서 종료)
5. 본문 발행 → `COUPANG_PARTNERS_REPLY_DELAY_SEC`(기본 5초) 대기 → 첫 댓글 발행

> ⚠️ 첫 댓글 발행이 실패하면 본문만 올라간 상태로 남습니다(오류 메시지에 `post_id` 표시).
> 또 쿠팡 파트너스 API는 과다 호출 시 24시간 사용 정지될 수 있으니 하루 1~3회 이하로 운영하세요.
> 첫 댓글의 고지 문구는 공정위 추천보증 고지이므로 지우거나 바꾸지 마세요.

## 쿠팡 상품 원클릭 등록 (product_uploader.py)

상품 정보 JSON을 작성해 쿠팡에 바로 등록합니다.

```bash
# 1. 예제 복사 후 실제 값 입력
cp product_example.json my-product.json
# → my-product.json 편집 (상품명, 가격, 이미지 URL, 고시정보 등)

# 2. 카테고리 추천 (상품명으로 쿠팡 카테고리 코드 추천)
python product_uploader.py my-product.json --recommend-category
# → 추천 코드를 my-product.json의 displayCategoryCode에 입력

# 3. 카테고리 필수 고시정보/구매옵션 확인
python product_uploader.py my-product.json --category-meta
# → 필수 notices(고시정보), attributes(구매옵션)를 JSON에 반영

# 4. 미리보기 (API 호출 없이 페이로드 검증)
python product_uploader.py my-product.json --dry-run

# 5. 실제 등록 (확인 프롬프트 표시)
python product_uploader.py my-product.json

# 6. 등록 + 승인요청까지 한 번에
python product_uploader.py my-product.json --yes --request-approval
```

> ⚠️ 쿠팡 API는 테스트 환경이 없습니다. 등록 호출 즉시 실제 판매 환경에 반영됩니다.
> 반드시 `--dry-run`으로 먼저 확인하고, IP 화이트리스트에 등록된 PC에서 실행하세요.
> 등록 후 카테고리는 변경할 수 없습니다.

## 참고

- 스레드 소개글은 480자 이내로 자동 조정됩니다 (Threads 제한 500자).
- 대표 이미지가 없는 상품은 텍스트만 발행됩니다.
- 소개글 생성 AI를 OpenAI/Claude로 바꾸고 싶으면 `ai_writer.py`의
  `generate_post_text` 함수만 교체하면 됩니다.
