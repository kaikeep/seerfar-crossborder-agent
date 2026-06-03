#!/usr/bin/env python3
"""诊断：登录后截图，看看是验证码还是报错"""
import os, sys, json, time
from pathlib import Path
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
load_dotenv(HERE / ".env")

username = os.environ.get("SEERFAR_USERNAME", "")
password = os.environ.get("SEERFAR_PASSWORD", "")

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, slow_mo=250)
    page = browser.new_page(viewport={"width": 1600, "height": 900})

    print("1. 打开登录页...")
    page.goto("https://www.seerfar.com/admin/sign-in.html", wait_until="networkidle", timeout=60000)
    page.wait_for_timeout(2000)
    page.screenshot(path=str(HERE / "debug_01_before.png"))

    print("2. 填写账号...")
    user_input = page.get_by_role("textbox", name="邮箱/手机号/子账号登录名")
    user_input.click()
    user_input.fill(username)
    page.wait_for_timeout(500)
    page.screenshot(path=str(HERE / "debug_02_username.png"))

    print("3. 填写密码...")
    pwd_input = page.get_by_role("textbox", name="请输入您的密码")
    pwd_input.click()
    pwd_input.fill(password)
    page.wait_for_timeout(500)
    page.screenshot(path=str(HERE / "debug_03_password.png"))

    print("4. 点击登录...")
    login_btn = page.get_by_role("button", name="登录")
    login_btn.click()
    page.wait_for_timeout(3000)

    print(f"5. 登录后 URL: {page.url}")
    page.screenshot(path=str(HERE / "debug_04_after_login.png"))

    # Check for error messages on page
    body_text = page.locator("body").inner_text(timeout=5000)
    print(f"6. 页面文本 (前500字):\n{body_text[:500]}")

    # Check for common captcha elements
    try:
        captcha = page.locator('[class*="captcha"], [class*="slide"], [class*="verify"], iframe[src*="captcha"], iframe[src*="verify"]').first
        if captcha.count():
            print("7. ⚠️ 检测到验证码元素!")
        else:
            print("7. 未检测到明显验证码")
    except Exception as e:
        print(f"7. 检查验证码时出错: {e}")

    # Check for error toast
    try:
        error_el = page.locator('.el-message--error, .el-alert--error, [class*="error"], [class*="danger"]').first
        if error_el.count():
            print(f"8. ⚠️ 检测到错误提示: {error_el.text_content(timeout=2000)}")
        else:
            print("8. 未检测到错误提示")
    except Exception as e:
        print(f"8. 检查错误提示时出错: {e}")

    # Check for SMS verification
    try:
        sms_el = page.locator('text=短信, text=验证码, input[placeholder*="验证码"]').first
        if sms_el.count():
            print("9. ⚠️ 检测到短信验证码输入框")
        else:
            print("9. 未检测到短信验证码")
    except:
        pass

    # Also save the HTML
    with open(str(HERE / "debug_04_page.html"), "w", encoding="utf-8") as f:
        f.write(page.content())

    browser.close()
    print("\n诊断完成！截图已保存到 login/debug_*.png")
