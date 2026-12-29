"""
Threads API 클라이언트 (2단계 발행: 컨테이너 생성 → 발행)
필요 권한: threads_basic, threads_content_publish

- publish_post(text, image_url, reply_to_id) : 본문(또는 답글) 발행
- publish_reply(parent_post_id, text)        : 기존 게시물의 첫 댓글 발행
  (Threads Graph API 의 reply_to_id 파라미터 사용)
"""
import time

import requests

GRAPH_BASE = "https://graph.threads.net/v1.0"


class ThreadsApiError(RuntimeError):
    pass


class ThreadsAuthError(ThreadsApiError):
    pass


class ThreadsClient:
    def __init__(self, user_id: str, access_token: str):
        self.user_id = user_id
        self.access_token = access_token
        self._token_checked = False

    def _post(self, endpoint: str, data: dict) -> dict:
        data = {**data, "access_token": self.access_token}
        try:
            resp = requests.post(f"{GRAPH_BASE}/{endpoint}", data=data, timeout=30)
        except requests.RequestException as e:
            raise ThreadsApiError(f"Threads API 요청 실패: {e}")
        try:
            body = resp.json()
        except ValueError:
            raise ThreadsApiError(f"Threads API 응답 파싱 실패 (HTTP {resp.status_code})")
        if "error" in body:
            err = body["error"]
            msg = err.get("message", err)
            detail = (
                f"{msg} (code={err.get('code')}, "
                f"subcode={err.get('error_subcode')}, "
                f"fbtrace={err.get('fbtrace_id')})"
            )
            if err.get("code") == 190 or "access token" in str(msg).lower():
                raise ThreadsAuthError(f"Threads 인증 오류: {detail}")
            raise ThreadsApiError(f"Threads API 오류 [{endpoint}]: {detail}")
        return body

    def _container_status(self, creation_id: str) -> dict:
        try:
            resp = requests.get(
                f"{GRAPH_BASE}/{creation_id}",
                params={
                    "fields": "status,error_message",
                    "access_token": self.access_token,
                },
                timeout=15,
            )
            return resp.json()
        except (requests.RequestException, ValueError):
            return {}

    def validate_token(self) -> bool:
        """토큰 유효성을 확인합니다."""
        try:
            resp = requests.get(
                f"{GRAPH_BASE}/me",
                params={"fields": "id", "access_token": self.access_token},
                timeout=15,
            )
            return "id" in resp.json()
        except Exception:
            return False

    def refresh_token(self) -> str:
        """장기 토큰을 갱신합니다 (60일 유효). 갱신된 토큰을 반환합니다."""
        try:
            resp = requests.get(
                f"{GRAPH_BASE}/refresh_access_token",
                params={
                    "grant_type": "th_refresh_token",
                    "access_token": self.access_token,
                },
                timeout=30,
            )
            body = resp.json()
        except Exception as e:
            raise ThreadsAuthError(f"토큰 갱신 실패: {e}")
        new_token = body.get("access_token")
        if not new_token:
            raise ThreadsAuthError(f"토큰 갱신 실패: {body}")
        self.access_token = new_token
        return new_token

    def _ensure_token(self) -> None:
        if self._token_checked:
            return
        if not self.validate_token():
            print("[Threads] 토큰이 만료되어 갱신을 시도합니다…")
            self.refresh_token()
            print("[Threads] 토큰 갱신 완료")
        self._token_checked = True

    def publish_post(
        self,
        text: str,
        image_url: "str | None" = None,
        reply_to_id: "str | None" = None,
    ) -> str:
        """게시물을 스레드에 발행하고 게시물 ID를 반환합니다.

        reply_to_id 를 넘기면 해당 게시물의 답글(댓글)로 발행됩니다.
        기존 호출 방식(publish_post(text, image_url))은 그대로 동작합니다.
        """
        self._ensure_token()

        payload: dict = {"media_type": "IMAGE" if image_url else "TEXT", "text": text}
        if image_url:
            payload["image_url"] = image_url
        if reply_to_id:
            payload["reply_to_id"] = reply_to_id
        container = self._post(f"{self.user_id}/threads", payload)
        creation_id = container.get("id")
        if not creation_id:
            raise ThreadsApiError(f"컨테이너 생성 실패: {container}")

        # 컨테이너가 준비(FINISHED)될 때까지 상태 확인 (최대 약 60초)
        for _ in range(12):
            status = self._container_status(creation_id)
            state = status.get("status")
            if state == "FINISHED":
                break
            if state == "ERROR":
                raise ThreadsApiError(
                    f"컨테이너 처리 오류: {status.get('error_message') or status}"
                )
            time.sleep(5)

        try:
            published = self._post(
                f"{self.user_id}/threads_publish", {"creation_id": creation_id}
            )
        except ThreadsApiError:
            # Fatal 같은 일시 오류는 한 번만 재시도
            time.sleep(10)
            published = self._post(
                f"{self.user_id}/threads_publish", {"creation_id": creation_id}
            )
        post_id = published.get("id")
        if not post_id:
            raise ThreadsApiError(f"발행 실패: {published}")
        return post_id

    def publish_reply(self, parent_post_id: str, text: str) -> str:
        """이미 발행된 게시물의 첫 댓글로 텍스트를 발행하고 게시물 ID를 반환합니다."""
        if not parent_post_id:
            raise ThreadsApiError("댓글을 달 대상 게시물 ID가 없습니다.")
        return self.publish_post(text, None, reply_to_id=parent_post_id)
