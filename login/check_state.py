#!/usr/bin/env python3
"""临时检查 seerfar_state.json 的 cookie 有效期"""
import json, base64
from urllib.parse import unquote
from datetime import datetime, timezone, timedelta

state = json.loads(open("seerfar_state.json", encoding="utf-8").read())

for c in state.get("cookies", []):
    name = c.get("name")
    domain = c.get("domain")
    expires = c.get("expires", "no expiry")
    if "seerfar" in domain:
        print(f"Cookie: {name} @ {domain}  expires: {expires}")
        if name == "userInfo":
            val = unquote(c.get("value", ""))
            info = json.loads(val)
            token = info.get("token", "")
            parts = token.split(".")
            payload_b64 = parts[1] + "=" * ((4 - len(parts[1]) % 4) % 4)
            payload = json.loads(base64.urlsafe_b64decode(payload_b64))
            exp = payload.get("exp")
            if exp:
                bj = datetime.fromtimestamp(exp, tz=timezone.utc) + timedelta(hours=8)
                now = datetime.now(timezone.utc) + timedelta(hours=8)
                print(f"  Token expiry (Beijing): {bj}")
                print(f"  Current time (Beijing): {now}")
                print(f"  Valid: {exp > datetime.now(timezone.utc).timestamp()}")
