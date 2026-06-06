# -*- coding: utf-8 -*-
"""
通知服务 — 钉钉 Webhook + 邮件（SMTP）

配置方式（环境变量或 .env 文件）：
  DINGTALK_WEBHOOK   钉钉机器人 Webhook URL（设置了才发钉钉）
  SMTP_HOST          邮件服务器主机（设置了才发邮件）
  SMTP_PORT          端口（默认 465）
  SMTP_USER          发件人
  SMTP_PASS          密码/授权码
  NOTIFY_TO          收件人，多个用逗号分隔

使用示例：
  from services.notifier import notify_pipeline_done, notify_candidate_ready
  notify_pipeline_done(result_dict)
  notify_candidate_ready(candidate_id, candidate_name, profit_rate, listing_title)
"""
import json
import os
import smtplib
import traceback
from email.message import EmailMessage
from typing import Any, Dict, List, Optional

import requests

# ────────────────────────────────────────
# 从环境变量读配置
# ────────────────────────────────────────
DINGTALK_WEBHOOK = os.getenv("DINGTALK_WEBHOOK", "")
WECHAT_WEBHOOK = os.getenv("WECHAT_WEBHOOK", "")   # 企业微信群机器人 Webhook
SERVERCHAN_SENDKEY = os.getenv("SERVERCHAN_SENDKEY", "")  # Server酱：推个人微信（sct.ftqq.com）
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
NOTIFY_TO_RAW = os.getenv("NOTIFY_TO", "")
NOTIFY_TO: List[str] = [e.strip() for e in NOTIFY_TO_RAW.split(",") if e.strip()]


# ────────────────────────────────────────
# 底层发送函数
# ────────────────────────────────────────

def _send_dingtalk(title: str, body: str) -> bool:
    """发送钉钉 Markdown 消息，失败返回 False。"""
    if not DINGTALK_WEBHOOK:
        return False
    try:
        payload = {
            "msgtype": "markdown",
            "markdown": {
                "title": title,
                "text": f"## {title}\n\n{body}",
            },
        }
        resp = requests.post(DINGTALK_WEBHOOK, json=payload, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("errcode", 0) != 0:
            print(f"[notifier] 钉钉返回错误: {data}")
            return False
        return True
    except Exception as e:
        print(f"[notifier] 钉钉发送失败: {e}")
        return False


def _send_wechat(title: str, body: str) -> bool:
    """发送企业微信群机器人 Markdown 消息（OpenClaw/运营推送通道）。失败返回 False。
    Webhook 从企业微信『群 → 添加机器人』获取，env WECHAT_WEBHOOK。"""
    if not WECHAT_WEBHOOK:
        return False
    try:
        payload = {"msgtype": "markdown", "markdown": {"content": f"## {title}\n{body}"}}
        resp = requests.post(WECHAT_WEBHOOK, json=payload, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("errcode", 0) != 0:
            print(f"[notifier] 企业微信返回错误: {data}")
            return False
        return True
    except Exception as e:
        print(f"[notifier] 企业微信发送失败: {e}")
        return False


def _send_serverchan(title: str, body: str) -> bool:
    """Server酱：把消息推到【个人微信】（无需企业微信/webhook，sct.ftqq.com 扫码绑定）。
    env SERVERCHAN_SENDKEY（SCT 开头的 SendKey）。失败返回 False。"""
    if not SERVERCHAN_SENDKEY:
        return False
    try:
        url = f"https://sctapi.ftqq.com/{SERVERCHAN_SENDKEY}.send"
        resp = requests.post(url, data={"title": title[:100], "desp": body}, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code", 0) != 0:
            print(f"[notifier] Server酱返回错误: {data}")
            return False
        return True
    except Exception as e:
        print(f"[notifier] Server酱发送失败: {e}")
        return False


def _send_email(subject: str, body: str) -> bool:
    """发送纯文本邮件，失败返回 False。"""
    if not (SMTP_HOST and SMTP_USER and SMTP_PASS and NOTIFY_TO):
        return False
    try:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = SMTP_USER
        msg["To"] = ", ".join(NOTIFY_TO)
        msg.set_content(body)

        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=15) as server:
            server.login(SMTP_USER, SMTP_PASS)
            server.send_message(msg)
        return True
    except Exception as e:
        print(f"[notifier] 邮件发送失败: {e}")
        return False


def _notify(title: str, body_md: str, body_plain: Optional[str] = None) -> Dict[str, bool]:
    """同时发送钉钉和邮件，返回各渠道是否成功。"""
    plain = body_plain or body_md.replace("**", "").replace("`", "")
    return {
        "dingtalk": _send_dingtalk(title, body_md),
        "wechat": _send_wechat(title, body_md),
        "serverchan": _send_serverchan(title, body_md),
        "email": _send_email(title, plain),
    }


def notify(title: str, body_md: str) -> Dict[str, bool]:
    """通用推送（gateway / OpenClaw 推候选用）。同时发钉钉/企业微信/邮件，返回各渠道结果。"""
    return _notify(title, body_md)


# ────────────────────────────────────────
# 业务事件通知
# ────────────────────────────────────────

def notify_pipeline_done(result: Dict[str, Any]) -> Dict[str, bool]:
    """每日流水线完成后发通知。"""
    status = result.get("status", "?")
    duration = result.get("duration_seconds", 0)
    stages = result.get("stages", {})

    status_emoji = {"success": "✅", "partial": "⚠️", "failed": "❌", "skipped": "⏭"}.get(status, "❓")

    # 各阶段摘要
    lines = []
    stage_names = {"import": "数据导入", "score": "评分计算", "selection": "选品", "orchestrate": "编排"}
    for key, label in stage_names.items():
        s = stages.get(key, {})
        st = s.get("status", "skipped")
        emoji = {"success": "✅", "failed": "❌", "skipped": "⏭", "partial": "⚠️"}.get(st, "❓")
        detail = ""
        if key == "import" and st == "success":
            detail = f" · {s.get('total_rows_inserted', 0)} 行 / {s.get('files_processed', 0)} 文件"
        elif key == "selection" and st == "success":
            n = len(s.get("candidates_saved", []))
            detail = f" · {n} 个候选"
        elif key == "orchestrate" and st == "success":
            ready = s.get("ready_count", 0)
            detail = f" · {ready} 个就绪"
        lines.append(f"{emoji} **{label}**: {st}{detail}")

    body_md = (
        f"{status_emoji} **每日流水线{status_emoji}**\n\n"
        + "\n\n".join(lines)
        + f"\n\n⏱ 耗时: {duration}s\n"
        f"🕐 完成: {result.get('finished_at', '?')}"
    )
    return _notify(f"[Seerfar] 每日流水线 {status}", body_md)


def notify_candidate_ready(
    candidate_id: str,
    name_cn: str,
    profit_rate: float,
    listing_title: str = "",
    sell_price_rub: float = 0,
) -> Dict[str, bool]:
    """单个候选商品到达 READY_FOR_REVIEW 时发通知。"""
    profit_pct = f"{profit_rate * 100:.1f}%"
    profit_emoji = "💚" if profit_rate >= 0.30 else ("💛" if profit_rate >= 0.15 else "🔴")

    body_md = (
        f"🎉 **新候选就绪：{name_cn}**\n\n"
        f"{profit_emoji} 利润率: **{profit_pct}**\n\n"
        f"💰 售价: {sell_price_rub:.0f}₽\n\n"
        + (f"🇷🇺 标题: {listing_title[:80]}{'…' if len(listing_title) > 80 else ''}\n\n" if listing_title else "")
        + f"🔑 ID: `{candidate_id}`\n\n"
        "▶ 打开 react_replay.html 审核"
    )
    return _notify(f"[Seerfar] 候选就绪: {name_cn} ({profit_pct})", body_md)


def notify_error(context: str, error: str, candidate_id: str = "") -> Dict[str, bool]:
    """系统错误通知（如 sourcing 失败、listing 崩溃）。"""
    body_md = (
        f"🚨 **系统错误**\n\n"
        f"📍 位置: {context}\n\n"
        f"❌ 错误: `{error[:300]}`\n\n"
        + (f"🔑 候选: `{candidate_id}`\n\n" if candidate_id else "")
    )
    return _notify(f"[Seerfar] ⚠️ 错误: {context}", body_md)


def notify_test() -> Dict[str, bool]:
    """测试通知配置是否生效。"""
    body_md = (
        "✅ **通知配置测试成功**\n\n"
        "如果你看到这条消息，说明钉钉/邮件通知已正常工作。\n\n"
        "Seerfar 跨境电商运营 Agent 系统"
    )
    return _notify("[Seerfar] 通知测试", body_md)


def is_configured() -> Dict[str, bool]:
    """返回各通知渠道是否已配置。"""
    return {
        "dingtalk": bool(DINGTALK_WEBHOOK),
        "wechat": bool(WECHAT_WEBHOOK),
        "serverchan": bool(SERVERCHAN_SENDKEY),
        "email": bool(SMTP_HOST and SMTP_USER and SMTP_PASS and NOTIFY_TO),
    }
