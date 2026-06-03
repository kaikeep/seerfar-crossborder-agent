import argparse
import base64
import json
import os
from datetime import datetime, timedelta, timezone

def decode_jwt_payload(token: str):
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    data = base64.urlsafe_b64decode(payload.encode())
    return json.loads(data.decode("utf-8"))

def fmt(ts: int):
    return datetime.fromtimestamp(ts, timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S 中国时间")

parser = argparse.ArgumentParser(description="Decode JWT issue/expiry time.")
parser.add_argument("token", nargs="?", help="JWT token. If omitted, reads SEERFAR_TOKEN.")
args = parser.parse_args()

token = args.token or os.getenv("SEERFAR_TOKEN", "").strip()
if not token:
    raise SystemExit("请传入 token，或设置环境变量 SEERFAR_TOKEN。")

p = decode_jwt_payload(token)
print(json.dumps(p, ensure_ascii=False, indent=2))
print("签发时间 iat:", fmt(p["iat"]))
print("过期时间 exp:", fmt(p["exp"]))
print("理论有效期小时:", (p["exp"] - p["iat"]) / 3600)
print("理论有效期天数:", (p["exp"] - p["iat"]) / 86400)
