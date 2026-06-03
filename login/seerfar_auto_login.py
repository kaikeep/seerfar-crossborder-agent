# -*- coding: utf-8 -*-
"""
seerfar_auto_login.py

方案 B：Playwright 自动输入账号密码登录 Seerfar，并保存 seerfar_state.json。

能力：
1. 自动打开 Seerfar 登录页
2. 自动填写账号、密码
3. 自动点击登录
4. 如果出现滑块/验证码/短信验证，程序会暂停，等你人工处理
5. 登录成功后自动保存 seerfar_state.json
6. 保存后可供 requests 脚本自动读取 Authorization token / visitorId / Cookie

安装：
    pip install playwright python-dotenv requests
    playwright install chromium

运行：
    python seerfar_auto_login.py

建议：
    账号密码放到 .env，不要写死在代码里。
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

import requests
from dotenv import load_dotenv
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


BASE_DIR = Path(__file__).resolve().parent
STATE_PATH = BASE_DIR / "seerfar_state.json"
DEBUG_DIR = BASE_DIR / "logs" / "debug"

LOGIN_URL = os.getenv("SEERFAR_LOGIN_URL", "https://www.seerfar.com/admin/sign-in.html")
ADMIN_URL = os.getenv("SEERFAR_ADMIN_URL", "https://www.seerfar.com/admin/")
USER_CENTER_API = "https://biz.seerfar.com/user-center/user"


def ensure_dirs() -> None:
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)


def now_str() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def save_debug(page, name: str) -> None:
    ensure_dirs()
    ts = now_str()
    png = DEBUG_DIR / f"{name}_{ts}.png"
    html = DEBUG_DIR / f"{name}_{ts}.html"

    try:
        page.screenshot(path=str(png), full_page=True)
        print(f"调试截图已保存：{png}")
    except Exception as e:
        print(f"保存截图失败：{e}")

    try:
        html.write_text(page.content(), encoding="utf-8")
        print(f"页面 HTML 已保存：{html}")
    except Exception as e:
        print(f"保存 HTML 失败：{e}")


def get_env_required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"没有读取到 {name}。\n"
            f"请在当前目录新建 .env，并写入：\n"
            f"SEERFAR_USERNAME=你的账号\n"
            f"SEERFAR_PASSWORD=你的密码"
        )
    return value


def is_login_page(page) -> bool:
    """
    Only trust the URL. Looking at body text for the word '登录' gives false
    positives because the dashboard has '退出登录' / '上次登录时间'.
    """
    url = page.url.lower()
    return "sign-in" in url or url.endswith("/login") or "/login?" in url


def wait_until_logged_in(page, max_wait_seconds: int = 300) -> bool:
    """
    登录后等待进入后台。
    如果出现验证码/滑块，你可以在浏览器里手动处理。
    """
    print("正在等待登录成功...")
    print("如果出现滑块/验证码/短信验证，请在浏览器中手动处理。")

    start = time.time()

    while time.time() - start < max_wait_seconds:
        current_url = page.url
        print(f"当前页面：{current_url}")

        if not is_login_page(page):
            print("检测到已经离开登录页。")
            return True

        time.sleep(3)

    return False


def click_if_exists(page, locator_candidates, timeout=3000) -> bool:
    for locator in locator_candidates:
        try:
            locator.click(timeout=timeout)
            return True
        except Exception:
            continue
    return False


def fill_if_exists(page, locator_candidates, value: str, timeout=5000) -> bool:
    for locator in locator_candidates:
        try:
            locator.click(timeout=timeout)
            locator.fill(value, timeout=timeout)
            return True
        except Exception:
            continue
    return False


def auto_fill_login_form(page, username: str, password: str) -> None:
    """
    使用多套 selector，避免页面语言/结构小改动导致失败。
    """
    print("准备填写账号...")

    username_ok = fill_if_exists(
        page,
        [
            page.get_by_role("textbox", name="邮箱/手机号/子账号登录名"),
            page.locator("input[placeholder*='邮箱']").first,
            page.locator("input[placeholder*='手机号']").first,
            page.locator("input[placeholder*='登录名']").first,
            page.locator("input[type='text']").first,
            page.locator("input").nth(0),
        ],
        username,
    )

    if not username_ok:
        save_debug(page, "not_found_username_input")
        raise RuntimeError("没有找到账号输入框。")

    print("准备填写密码...")

    password_ok = fill_if_exists(
        page,
        [
            page.get_by_role("textbox", name="请输入您的密码"),
            page.locator("input[placeholder*='密码']").first,
            page.locator("input[type='password']").first,
            page.locator("input").nth(1),
        ],
        password,
    )

    if not password_ok:
        save_debug(page, "not_found_password_input")
        raise RuntimeError("没有找到密码输入框。")

    # 可选：勾选“记住密码”
    try:
        remember = os.getenv("SEERFAR_REMEMBER_PASSWORD", "1").strip() == "1"
        if remember:
            click_if_exists(
                page,
                [
                    page.get_by_role("checkbox", name="记住密码"),
                    page.locator("input[type='checkbox']").first,
                    page.locator(".el-checkbox__inner").first,
                ],
                timeout=2000,
            )
    except Exception:
        pass

    print("点击登录按钮...")

    clicked = click_if_exists(
        page,
        [
            page.get_by_role("button", name="登录", exact=True),
            page.get_by_role("button", name="Sign in", exact=True),
            page.locator("button:has-text('登 录')").first,
            page.locator("button.el-button--primary:has-text('登录')").first,
            page.locator("button[type='submit']").first,
        ],
        timeout=5000,
    )

    if not clicked:
        save_debug(page, "not_found_login_button")
        raise RuntimeError("没有找到登录按钮。")


def extract_token_from_state(state_path: Path = STATE_PATH) -> Optional[str]:
    if not state_path.exists():
        return None

    state = json.loads(state_path.read_text(encoding="utf-8"))

    for cookie in state.get("cookies", []):
        if cookie.get("name") == "userInfo" and "seerfar.com" in cookie.get("domain", ""):
            raw = cookie.get("value", "")
            try:
                from urllib.parse import unquote
                info = json.loads(unquote(raw))
                return info.get("token")
            except Exception:
                return None

    return None


def extract_visitor_id_from_state(state_path: Path = STATE_PATH) -> Optional[str]:
    if not state_path.exists():
        return None

    state = json.loads(state_path.read_text(encoding="utf-8"))

    for origin in state.get("origins", []):
        if origin.get("origin") != "https://www.seerfar.com":
            continue

        for item in origin.get("localStorage", []):
            if item.get("name") == "fingerprint":
                try:
                    fp = json.loads(item.get("value") or "{}")
                    return fp.get("visitorId")
                except Exception:
                    return None

    return None


def verify_state_with_requests() -> bool:
    """
    保存 state 后，用 requests 验证 token 是否真的可用。
    """
    token = extract_token_from_state()
    visitor_id = extract_visitor_id_from_state()

    if not token:
        print("没有从 seerfar_state.json 中提取到 token。")
        return False

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json, text/plain, */*",
        "Client-Language": "zh-CN",
        "Authorization": f"Bearer {token}",
        "Origin": "https://www.seerfar.com",
        "Referer": "https://www.seerfar.com/admin/",
    }

    if visitor_id:
        headers["visitorId"] = visitor_id

    try:
        resp = requests.get(USER_CENTER_API, headers=headers, timeout=20)
        print("requests 验证 HTTP:", resp.status_code)

        try:
            data = resp.json()
            print("接口 code:", data.get("code"), "msg:", data.get("msg"))
            return resp.status_code == 200 and data.get("code") == 200
        except Exception:
            print(resp.text[:300])
            return False

    except Exception as e:
        print("requests 验证失败:", e)
        return False


def main() -> int:
    load_dotenv()

    username = get_env_required("SEERFAR_USERNAME")
    password = get_env_required("SEERFAR_PASSWORD")

    headless = os.getenv("SEERFAR_HEADLESS", "0").strip() == "1"
    slow_mo = int(os.getenv("SEERFAR_SLOW_MO", "250"))

    ensure_dirs()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            slow_mo=slow_mo,
        )

        context = browser.new_context(
            viewport={"width": 1600, "height": 900},
        )

        page = context.new_page()

        print("打开 Seerfar 登录页：", LOGIN_URL)
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)

        try:
            auto_fill_login_form(page, username, password)
        except Exception as e:
            save_debug(page, "auto_fill_failed")
            raise e

        logged = wait_until_logged_in(page, max_wait_seconds=300)

        if not logged:
            save_debug(page, "login_timeout")
            print("登录等待超时。你可以手动完成登录后，再按 Enter 保存登录态。")
            input("如果你已经在浏览器中完成登录，请按 Enter；否则 Ctrl+C 退出：")

        # 进入后台，让 cookie/localStorage 充分写入
        try:
            print("尝试进入后台页：", ADMIN_URL)
            page.goto(ADMIN_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
        except Exception:
            pass

        print("保存登录态到：", STATE_PATH)
        context.storage_state(path=str(STATE_PATH))

        browser.close()

    print("登录态保存完成。")

    ok = verify_state_with_requests()
    if ok:
        print("验证成功：seerfar_state.json 可用于 requests。")
        return 0

    print("验证失败：已保存 state，但 requests 还不能确认 token 可用。")
    print("请检查是否仍在登录页、是否有验证码未完成、或接口返回 401/403。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
