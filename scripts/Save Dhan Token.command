#!/bin/zsh
# Double-click. Copy Dhan's access token, or paste it into the notepad that opens and press Cmd+S.
# The token goes only into .env on this Mac. It is never shown, and it is removed from the notepad.
cd "${0:A:h}/.." || exit 1
.venv/bin/python - "${1:-.env}" "${2:-$HOME/Dhan Notepad.txt}" <<'PY'
import os, re, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, ".")
from dotenv import dotenv_values
from core.token_keeper import KEY, expires_at, save_token

env, pad = Path(sys.argv[1]), Path(sys.argv[2])
JWT = re.compile(r"[\w-]+\.[\w-]+\.[\w-]+")
if not pad.exists():
    os.close(os.open(pad, os.O_WRONLY | os.O_CREAT, 0o600))
    pad.write_text("Paste the Dhan access token on the line below, then press Cmd+S.\n\n")
subprocess.run(["open", "-e", str(pad)])
print("\nCopy the Dhan access token, or paste it into the notepad and press Cmd+S.\nWaiting up to 15 minutes...", flush=True)
old, told = dotenv_values(env).get(KEY) or "", False
for _ in range(900):
    clip = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout
    found = {t for t in JWT.findall(clip + "\n" + pad.read_text(errors="ignore")) if expires_at(t) > time.time()}
    new = found - {old}
    if new:
        token = max(new, key=expires_at)
        save_token(env, token)
        text = pad.read_text(errors="ignore")
        if any(t in text for t in found):
            for t in found:
                text = text.replace(t, "")
            pad.write_text(text)
        subprocess.run(["pbcopy"], input="", text=True)
        until = time.strftime("%d %b %H:%M", time.localtime(expires_at(token)))
        print(f"\nSaved. Valid until {until}. The bot picks it up within a minute.\nYou can close this window.")
        break
    if found and not told:
        told = True
        print("\nThat is the token the bot already has. Create a new one on Dhan and copy that.", flush=True)
    time.sleep(1)
else:
    print("\nNo new token was found. Double-click the file to try again.")
PY
