#!/usr/bin/env python3
"""完整版：登录 + 保存 state + 提取 token"""
import os, sys, json, time, base64
from pathlib import Path
from urllib.parse import unquote
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
STATE_PATH = HERE / "seerfar_state.json"
SECRET_DIR = HERE / ".secrets"
TOKEN_FILE = SECRET_DIR / "seerfar_token.txt"
AUTH_FILE = SECRET_DIR / "seerfar_authorization.txt"
META_FILE = SECRET_DIR / "seerfar_token_meta.json"

load_dotenv(HERE / ".env")
username = os.environ.get("SEERFAR_USERNAME", "")
password = os.environ.get("SEERFAR_PASSWORD", "")
LOGIN_URL = "https://www.seerfar.com/admin/sign-in.html"

print("启动浏览器...")
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, slow_mo=200)
    context = browser.new_context(viewport={"width": 1600, "height": 900})
    page = context.new_page()

    print("打开登录页...")
    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(2000)

    print("填写账号...")
    page.get_by_role("textbox", name="邮箱/手机号/子账号登录名").fill(username)

    print("填写密码...")
    page.get_by_role("textbox", name="请输入您的密码").fill(password)

    print("点击登录...")
    page.get_by_role("button", name="登录").click()
    page.wait_for_timeout(5000)

    print(f"当前 URL: {page.url}")

    if "sign-in" in page.url or "login" in page.url:
        print("⚠️ 仍在登录页，截图中...")
        page.screenshot(path=str(HERE / "login_stuck.png"))
        print("请手动处理验证码后，在此按 Enter...")
        input()
        print(f"手动处理后 URL: {page.url}")

    # 多等一会儿让 cookie 写入
    page.wait_for_timeout(3000)
    
    print("保存登录态...")
    context.storage_state(path=str(STATE_PATH))
    print(f"已保存: {STATE_PATH}")

    browser.close()

print("\n提取 token...")

state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
found = False
for c in state.get("cookies", []):
    if c.get("name") == "userInfo" and "seerfar" in c.get("domain", ""):
        val = unquote(c.get("value", ""))
        info = json.loads(val)
        token = info.get("token", "")
        
        SECRET_DIR.mkdir(exist_ok=True)
        TOKEN_FILE.write_text(token, encoding="utf-8")
        AUTH_FILE.write_text(f"Bearer {token}", encoding="utf-8")
        
        # 解码 JWT
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * ((4 - len(payload_b64) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        from datetime import datetime, timezone, timedelta
        exp = payload.get("exp")
        beijing = datetime.fromtimestamp(exp, tz=timezone.utc) + timedelta(hours=8)
        now_ts = datetime.now(timezone.utc).timestamp()
        
        print(f"✅ 登录成功！")
        print(f"Token 过期时间(北京): {beijing}")
        print(f"是否有效: {exp and exp > now_ts}")
        print(f"Token 前30位: {token[:30]}...")
        print(f"\n已写入:")
        print(f"  {TOKEN_FILE}")
        print(f"  {AUTH_FILE}")
        found = True
        break

if not found:
    print("❌ 未找到 userInfo cookie，检查 seerfar_state.json 内容")
    print(json.dumps(state.get("cookies", [])[:3], indent=2, ensure_ascii=False)[:500])
    sys.exit(1)

print("\n✅ 登录完成！")
