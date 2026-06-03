import argparse
import base64
import json
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import unquote


BASE_URL = "https://www.seerfar.com"
_HERE = Path(__file__).resolve().parent
PROFILE_DIR = _HERE / "seerfar_profile"
SECRET_DIR = _HERE / ".secrets"

TOKEN_FILE = SECRET_DIR / "seerfar_token.txt"
AUTH_FILE = SECRET_DIR / "seerfar_authorization.txt"
META_FILE = SECRET_DIR / "seerfar_token_meta.json"


def ensure_dirs():
    SECRET_DIR.mkdir(exist_ok=True)


def decode_jwt_payload(token: str) -> dict:
    """
    解码 JWT payload，不校验签名，只读取 exp/iat 等信息。
    """
    try:
        payload = token.split(".")[1]
        payload += "=" * ((4 - len(payload) % 4) % 4)
        return json.loads(base64.urlsafe_b64decode(payload.encode("utf-8")))
    except Exception as e:
        raise ValueError(f"JWT 解析失败：{e}")


def parse_userinfo_cookie_value(value: str) -> dict:
    """
    Playwright storage_state 里的 userInfo cookie value 是 URL 编码后的 JSON：
    {%22userId%22:64480,%22token%22:%22xxx%22}
    """
    decoded = unquote(value)

    try:
        return json.loads(decoded)
    except Exception:
        # 有些情况下可能被二次编码
        decoded2 = unquote(decoded)
        return json.loads(decoded2)


def find_token_from_cookies(cookies: list) -> str | None:
    """
    从 cookies 中寻找 Seerfar 的 userInfo cookie，并提取 token。
    """
    for c in cookies:
        name = c.get("name")
        domain = c.get("domain", "")

        if name == "userInfo" and "seerfar.com" in domain:
            info = parse_userinfo_cookie_value(c.get("value", ""))
            token = info.get("token")
            if token:
                return token

    return None


def get_token_from_storage_state(state_file: str) -> str:
    """
    从 Playwright storage_state JSON 文件中提取 token。
    """
    path = Path(state_file)

    if not path.exists():
        raise FileNotFoundError(f"找不到文件：{path}")

    data = json.loads(path.read_text(encoding="utf-8"))
    cookies = data.get("cookies", [])

    token = find_token_from_cookies(cookies)

    if not token:
        raise RuntimeError("没有在 storage_state 的 userInfo cookie 中找到 token")

    return token


def get_token_from_playwright_profile() -> str:
    """
    从 Playwright 持久化浏览器 profile 中读取 cookies，并提取 token。
    前提：你已经用 seerfar_profile 登录过。
    """
    if not PROFILE_DIR.exists():
        raise RuntimeError(
            f"找不到 {PROFILE_DIR}。请先运行登录脚本，保存 Seerfar 登录状态。"
        )

    from playwright.sync_api import sync_playwright  # lazy import

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=True,
        )

        page = context.new_page()
        page.goto(BASE_URL, wait_until="domcontentloaded")

        cookies = context.cookies()
        context.close()

    token = find_token_from_cookies(cookies)

    if not token:
        raise RuntimeError("没有从 Playwright profile 中找到 userInfo token，可能未登录或已失效")

    return token


def build_token_meta(token: str) -> dict:
    payload = decode_jwt_payload(token)

    now = int(time.time())

    iat = payload.get("iat")
    nbf = payload.get("nbf")
    exp = payload.get("exp")
    user_id = payload.get("userId")
    issuer = payload.get("iss")
    client_type = payload.get("clientType")

    if not exp:
        raise RuntimeError("JWT 中没有 exp 字段，无法判断过期时间")

    remain_seconds = exp - now

    def fmt(ts):
        if not ts:
            return None

        utc_time = datetime.fromtimestamp(ts, tz=timezone.utc)
        beijing_time = utc_time + timedelta(hours=8)

        return {
            "timestamp": ts,
            "utc": utc_time.strftime("%Y-%m-%d %H:%M:%S"),
            "beijing": beijing_time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    return {
        "user_id": user_id,
        "issuer": issuer,
        "client_type": client_type,
        "iat": fmt(iat),
        "nbf": fmt(nbf),
        "exp": fmt(exp),
        "remain_seconds": remain_seconds,
        "remain_hours": round(remain_seconds / 3600, 2),
        "is_expired": remain_seconds <= 0,
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def write_token_files(token: str):
    """
    写入 token 文件。
    """
    ensure_dirs()

    meta = build_token_meta(token)

    TOKEN_FILE.write_text(token, encoding="utf-8")
    AUTH_FILE.write_text(f"Bearer {token}", encoding="utf-8")
    META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n已写入文件：")
    print(f"- {TOKEN_FILE}")
    print(f"- {AUTH_FILE}")
    print(f"- {META_FILE}")

    print("\nToken 状态：")
    print("用户ID：", meta.get("user_id"))
    print("签发方：", meta.get("issuer"))
    print("过期时间 北京：", meta["exp"]["beijing"])
    print("剩余小时：", meta["remain_hours"])
    print("是否过期：", meta["is_expired"])

    if meta["is_expired"]:
        print("\n[!] 当前 token 已过期，请重新登录后再提取。")
    elif meta["remain_hours"] < 6:
        print("\n[!] 当前 token 剩余时间较短，建议重新登录刷新 token。")


def check_existing_token():
    if not TOKEN_FILE.exists():
        print(f"没有找到 {TOKEN_FILE}")
        return

    token = TOKEN_FILE.read_text(encoding="utf-8").strip()

    if not token:
        print("token 文件为空")
        return

    meta = build_token_meta(token)

    print("\n当前本地 token 状态：")
    print(json.dumps(meta, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description="Seerfar token 提取工具")

    parser.add_argument(
        "mode",
        choices=["from-profile", "from-state", "check"],
        help=(
            "from-profile=从 Playwright profile 提取；"
            "from-state=从 storage_state JSON 提取；"
            "check=检查本地 token 文件有效期"
        ),
    )

    parser.add_argument(
        "--state",
        help="Playwright storage_state JSON 文件路径，例如 seerfar_state.json",
    )

    args = parser.parse_args()

    if args.mode == "from-profile":
        token = get_token_from_playwright_profile()
        write_token_files(token)

    elif args.mode == "from-state":
        if not args.state:
            raise RuntimeError("from-state 模式必须传入 --state 文件路径")

        token = get_token_from_storage_state(args.state)
        write_token_files(token)

    elif args.mode == "check":
        check_existing_token()


if __name__ == "__main__":
    main()