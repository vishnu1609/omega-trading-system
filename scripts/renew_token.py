"""
Auto-renew Dhan access token using TOTP.

Setup:
  1. Enable TOTP on api.dhan.co → DhanHQ Trading APIs → Setup TOTP
  2. Save the TOTP secret (base32 string) to .env as DHAN_TOTP_SECRET
  3. Save your 6-digit Dhan PIN to .env as DHAN_PIN
  4. Add cron: 50 8 * * 1-5 cd /home/ubuntu/omega-trading-system && venv/bin/python3 scripts/renew_token.py

Endpoint: POST https://auth.dhan.co/app/generateAccessToken
"""

import os
import sys
import json
import logging
from pathlib import Path
from datetime import datetime

try:
    import pyotp
except ImportError:
    print("Installing pyotp...")
    os.system(f"{sys.executable} -m pip install pyotp -q")
    import pyotp

try:
    import httpx
except ImportError:
    import urllib.request
    import urllib.parse

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("renew_token")

PROJECT_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_DIR / ".env"

TELEGRAM_ALERT = True


def load_env() -> dict[str, str]:
    env = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def send_telegram(env: dict, msg: str) -> None:
    if not TELEGRAM_ALERT:
        return
    bot_token = env.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = env.get("TELEGRAM_CHAT_ID", "")
    if not bot_token or not chat_id:
        return
    try:
        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": msg, "parse_mode": "HTML"}).encode()
        urllib.request.urlopen(url, data, timeout=10)
    except Exception as e:
        log.warning("Telegram alert failed: %s", e)


def generate_token(client_id: str, pin: str, totp_secret: str) -> dict:
    totp_code = pyotp.TOTP(totp_secret).now()

    url = (
        f"https://auth.dhan.co/app/generateAccessToken"
        f"?dhanClientId={client_id}&pin={pin}&totp={totp_code}"
    )

    if "httpx" in sys.modules:
        resp = httpx.post(url, timeout=30)
        resp.raise_for_status()
        return resp.json()
    else:
        req = urllib.request.Request(url, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())


def update_env_file(env_path: Path, key: str, value: str) -> None:
    lines = env_path.read_text().splitlines() if env_path.exists() else []
    found = False
    for i, line in enumerate(lines):
        if line.strip().startswith(f"{key}="):
            lines[i] = f"{key}={value}"
            found = True
            break
    if not found:
        lines.append(f"{key}={value}")
    env_path.write_text("\n".join(lines) + "\n")


def restart_service() -> int:
    return os.system("sudo systemctl restart omega-trading")


def main() -> None:
    env = load_env()

    client_id = env.get("DHAN_CLIENT_ID", "")
    pin = env.get("DHAN_PIN", "")
    totp_secret = env.get("DHAN_TOTP_SECRET", "")

    if not client_id:
        log.error("DHAN_CLIENT_ID not set in .env")
        sys.exit(1)

    if not pin or not totp_secret:
        msg = "⚠️ <b>Token Renewal Failed</b>\nDHAN_PIN or DHAN_TOTP_SECRET not set in .env. Paste token manually."
        log.error("DHAN_PIN or DHAN_TOTP_SECRET not set in .env")
        send_telegram(env, msg)
        sys.exit(1)

    try:
        result = generate_token(client_id, pin, totp_secret)
    except Exception as e:
        msg = f"⚠️ <b>Token Renewal Failed</b>\n{e}\nPaste token manually at api.dhan.co"
        log.error("Token generation failed: %s", e)
        send_telegram(env, msg)
        sys.exit(1)

    token = result.get("accessToken", "")
    expiry = result.get("expiryTime", "")

    if not token:
        msg = f"⚠️ <b>Token Renewal Failed</b>\nAPI returned no token: {json.dumps(result)[:200]}"
        log.error("No accessToken in response: %s", result)
        send_telegram(env, msg)
        sys.exit(1)

    update_env_file(ENV_FILE, "DHAN_ACCESS_TOKEN", token)
    log.info("Token updated in .env (expires: %s)", expiry)

    rc = restart_service()
    if rc != 0:
        msg = f"⚠️ <b>Token renewed but restart failed</b>\nrc={rc}. Check VPS."
        log.error("Service restart failed: rc=%d", rc)
        send_telegram(env, msg)
        sys.exit(1)

    now = datetime.now().strftime("%H:%M")
    msg = f"✅ <b>Dhan Token Renewed</b>\n🕐 {now} IST\n📅 Expires: {expiry}\n🤖 Bot restarted"
    log.info("Token renewed successfully, bot restarted")
    send_telegram(env, msg)


if __name__ == "__main__":
    main()
