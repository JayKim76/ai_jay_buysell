"""
Threads 장기 토큰 확인·재발급 도우미

사용법:
    python get_threads_token.py --check   # .env 토큰이 살아 있으면 갱신해서 저장
    python get_threads_token.py           # OAuth 승인부터 다시 받아 장기 토큰 발급

재발급 시 필요한 것 (Meta 개발자 → 'Threads Auto Poster' 앱):
    - Threads 앱 ID / Threads 앱 시크릿 (앱 설정 → 기본 설정의 Threads 전용 항목)
    - 앱에 등록된 리디렉션 주소 (Threads 설정의 리디렉션 URI와 정확히 일치)

토큰 값은 화면에 출력하지 않고 .env의 THREADS_USER_ID / THREADS_ACCESS_TOKEN만
갱신합니다. 장기 토큰은 60일 유효하며, 만료 전에 --check를 돌리면 연장됩니다.
"""
import argparse
import re
import sys
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse
from zoneinfo import ZoneInfo

import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

ENV_PATH = Path(__file__).with_name(".env")
GRAPH = "https://graph.threads.net"
SEOUL_TZ = ZoneInfo("Asia/Seoul")


def read_env() -> dict:
    values = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^([A-Z0-9_]+)=(.*)$", line.strip())
            if m:
                values[m.group(1)] = m.group(2).strip()
    return values


def update_env(updates: dict) -> None:
    lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    seen = set()
    out = []
    for line in lines:
        m = re.match(r"^([A-Z0-9_]+)=", line.strip())
        if m and m.group(1) in updates:
            out.append(f"{m.group(1)}={updates[m.group(1)]}")
            seen.add(m.group(1))
        else:
            out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append(f"{key}={value}")
    ENV_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")


def expiry_note(expires_in) -> str:
    try:
        days = int(expires_in) // 86400
    except (TypeError, ValueError):
        return ""
    until = datetime.now(SEOUL_TZ) + timedelta(seconds=int(expires_in))
    return f" (약 {days}일 유효, {until:%Y-%m-%d}까지)"


def check_and_refresh() -> bool:
    token = read_env().get("THREADS_ACCESS_TOKEN", "")
    if not token:
        print("[확인] .env에 THREADS_ACCESS_TOKEN이 없습니다. 재발급이 필요합니다.")
        return False
    try:
        resp = requests.get(
            f"{GRAPH}/v1.0/me",
            params={"fields": "id,username", "access_token": token},
            timeout=15,
        )
        body = resp.json()
    except (requests.RequestException, ValueError) as e:
        print(f"[확인] 조회 실패: {e}")
        return False
    if "id" not in body:
        print("[확인] 토큰이 만료됐거나 무효입니다. 재발급이 필요합니다.")
        return False
    print(f"[확인] 토큰 유효 — 계정 @{body.get('username', '?')}")
    try:
        resp = requests.get(
            f"{GRAPH}/refresh_access_token",
            params={"grant_type": "th_refresh_token", "access_token": token},
            timeout=30,
        )
        refreshed = resp.json()
    except (requests.RequestException, ValueError) as e:
        print(f"[갱신] 실패: {e} — 기존 토큰은 그대로 둡니다.")
        return True
    new_token = refreshed.get("access_token")
    if not new_token:
        print("[갱신] 응답에 새 토큰이 없습니다. 기존 토큰은 그대로 둡니다.")
        return True
    update_env(
        {"THREADS_USER_ID": str(body["id"]), "THREADS_ACCESS_TOKEN": new_token}
    )
    print(f"[갱신] 새 토큰을 .env에 저장했습니다{expiry_note(refreshed.get('expires_in'))}.")
    return True


def extract_code(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("http"):
        code = parse_qs(urlparse(raw).query).get("code", [""])[0]
    else:
        code = raw
    return code.removesuffix("#_")


def reissue() -> None:
    print("Meta 개발자(developers.facebook.com) → 'Threads Auto Poster' 앱에서")
    print("Threads 앱 ID, Threads 앱 시크릿, 등록된 리디렉션 주소를 준비하세요.")
    print("(일반 앱 ID/시크릿이 아니라 Threads 전용 항목입니다)\n")
    app_id = input("Threads 앱 ID: ").strip()
    app_secret = input("Threads 앱 시크릿: ").strip()
    redirect_uri = input("리디렉션 주소: ").strip()
    if not (app_id and app_secret and redirect_uri):
        raise SystemExit("세 값을 모두 입력해야 합니다.")

    auth_url = "https://threads.net/oauth/authorize?" + urlencode(
        {
            "client_id": app_id,
            "redirect_uri": redirect_uri,
            "scope": "threads_basic,threads_content_publish",
            "response_type": "code",
        }
    )
    print("\n브라우저에서 승인 화면을 엽니다. 본인 Threads 계정으로 승인하세요.")
    print("승인 후 이동한 주소 전체를 복사해 아래에 붙여넣으세요.")
    webbrowser.open(auth_url)
    code = extract_code(input("\n리디렉션된 주소(또는 code 값): "))
    if not code:
        raise SystemExit("code를 찾지 못했습니다. 승인 직후 주소인지 확인하세요.")

    # 단기 토큰 (1시간)
    resp = requests.post(
        f"{GRAPH}/oauth/access_token",
        data={
            "client_id": app_id,
            "client_secret": app_secret,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code": code,
        },
        timeout=30,
    )
    short = resp.json()
    if "access_token" not in short:
        raise SystemExit(f"단기 토큰 교환 실패: {short}")

    # 장기 토큰 (60일)
    resp = requests.get(
        f"{GRAPH}/access_token",
        params={
            "grant_type": "th_exchange_token",
            "client_secret": app_secret,
            "access_token": short["access_token"],
        },
        timeout=30,
    )
    long = resp.json()
    if "access_token" not in long:
        raise SystemExit(f"장기 토큰 교환 실패: {long}")

    user_id = str(long.get("user_id") or short.get("user_id") or "")
    if not user_id:
        resp = requests.get(
            f"{GRAPH}/v1.0/me",
            params={"fields": "id", "access_token": long["access_token"]},
            timeout=15,
        )
        user_id = str(resp.json().get("id", ""))
    if not user_id:
        raise SystemExit("사용자 ID를 확인하지 못했습니다. .env는 바꾸지 않았습니다.")

    update_env({"THREADS_USER_ID": user_id, "THREADS_ACCESS_TOKEN": long["access_token"]})
    print(f"\n완료 — 장기 토큰을 .env에 저장했습니다{expiry_note(long.get('expires_in'))}.")
    print("이제 python main.py --dry-run 으로 확인하세요.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Threads 토큰 확인·재발급")
    parser.add_argument(
        "--check",
        action="store_true",
        help="기존 토큰이 살아 있으면 갱신만 하고 끝냅니다",
    )
    args = parser.parse_args()
    if args.check:
        if not check_and_refresh():
            print("재발급하려면: python get_threads_token.py")
        return
    if check_and_refresh():
        print("기존 토큰이 살아 있어 재발급 없이 갱신만 했습니다.")
        return
    reissue()


if __name__ == "__main__":
    main()
