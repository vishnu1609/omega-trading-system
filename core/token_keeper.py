"""Keeps the Dhan access token alive while the bot runs.

A Dhan token lasts 24 hours and can be renewed only while it is still valid, so it
is renewed 12 hours early and saved to .env. Renewing cancels the old token at once,
so whatever comes back is kept even if it looks odd. A token pasted into .env by hand is
picked up within a minute, with no restart. Needs no PIN or authenticator secret.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

import requests
from dotenv import dotenv_values

log = logging.getLogger(__name__)

RENEW_URL = "https://api.dhan.co/v2/RenewToken"
KEY = "DHAN_ACCESS_TOKEN"
RENEW_BEFORE_SEC = 12 * 3600
WARN_BEFORE_SEC = 3 * 3600
RETRY_SEC = 600
CHECK_SEC = 60


def expires_at(token: str) -> float:
    """When a token stops working (epoch seconds), or 0 if it is not a whole token."""
    try:
        _, body, signature = token.split(".")
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return float(claims["exp"]) if signature else 0.0
    except (ValueError, KeyError, TypeError):
        return 0.0


def find_token(answer: object, now: float) -> str:
    """The longest-lasting working token anywhere in Dhan's answer, or ""."""
    if isinstance(answer, str):
        return answer if expires_at(answer) > now else ""
    parts = answer.values() if isinstance(answer, dict) else answer if isinstance(answer, list) else []
    return max((find_token(p, now) for p in parts), key=expires_at, default="")


def write_private(path: Path, text: str) -> None:
    """Swap a file in whole, readable by its owner only."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def save_token(env_file: Path, token: str) -> None:
    """Replace only the token line."""
    lines = env_file.read_text().splitlines() if env_file.exists() else []
    new = f"{KEY}={token}"
    at = [i for i, line in enumerate(lines) if line.split("=")[0].strip() == KEY]
    if at:
        lines[at[-1]] = new      # the last one is the one dotenv uses
    else:
        lines.append(new)
    write_private(env_file, "\n".join(lines) + "\n")


class TokenKeeper:
    def __init__(self, env_file: Path, apply: Callable[[str], None],
                 notify: Callable[[str], None] = lambda message: None):
        self._env_file = env_file
        self._apply = apply
        self._notify = notify
        self._token = os.environ.get(KEY, "")
        self._next_try = 0.0
        self._warned = ""        # last warning sent for the current token

    def start(self, stop: threading.Event) -> None:
        def loop() -> None:
            while not stop.is_set():
                try:
                    self.check()
                except Exception as exc:
                    log.error("Token check failed: %s", type(exc).__name__)
                stop.wait(CHECK_SEC)
        threading.Thread(target=loop, daemon=True, name="dhan-token").start()

    def check(self) -> None:
        now = time.time()
        pasted = dotenv_values(self._env_file).get(KEY) or ""
        if pasted != self._token and expires_at(pasted) > now:
            self._use(pasted)
            log.info("New Dhan token picked up from .env, valid until %s", self._until())
        left = expires_at(self._token) - now
        if left <= 0:
            self._warn("expired", "The Dhan token has expired. Create a new one on web.dhan.co "
                                  "and paste it into .env; the bot will pick it up.")
        elif left < RENEW_BEFORE_SEC and now >= self._next_try:
            problem = self._renew(now)
            self._next_try = now + RETRY_SEC
            if problem in ("cancelled", "unreadable"):
                self._warn("dead", "Dhan no longer accepts the bot's token. Create a new one on "
                                    "web.dhan.co and paste it into .env.")
            elif problem:
                log.warning("Dhan token renewal failed (%s), trying again in %d min",
                            problem, RETRY_SEC // 60)
                if left < WARN_BEFORE_SEC:
                    self._warn("failing", f"The Dhan token can't be renewed and stops working at "
                                          f"{self._until()}. Create a new one on web.dhan.co.")

    def _renew(self, now: float) -> str:
        """Renew the token; returns what went wrong, or "" if nothing did."""
        try:
            resp = requests.get(RENEW_URL, timeout=60, headers={
                "access-token": self._token, "dhanClientId": os.environ.get("DHAN_CLIENT_ID", "")})
        except requests.RequestException as exc:
            return type(exc).__name__          # the text could hold the token
        if resp.status_code in (400, 401, 403):
            return "cancelled"
        if resp.status_code != 200:
            return f"HTTP {resp.status_code}"
        try:
            answer = resp.json()
        except ValueError:
            answer = resp.text.strip()
        token = find_token(answer, now)
        if not token:
            # the old token is gone by now, so keep the answer: the new one may be in it
            write_private(self._env_file.with_name(".dhan_renewal"), resp.text)
            log.error("Dhan's renewal answer had no token I recognise; saved to .dhan_renewal")
            return "unreadable"
        try:
            save_token(self._env_file, token)
        except OSError as exc:
            log.error("Renewed token could not be saved to .env: %s", type(exc).__name__)
        self._use(token)
        log.info("Dhan token renewed, valid until %s", self._until())
        return ""

    def _use(self, token: str) -> None:
        self._token = os.environ[KEY] = token
        self._next_try, self._warned = 0.0, ""
        self._apply(token)

    def _warn(self, kind: str, message: str) -> None:
        if self._warned != kind:
            self._warned = kind
            log.critical(message)
            self._notify(message)

    def _until(self) -> str:
        return time.strftime("%d %b %H:%M", time.localtime(expires_at(self._token)))
