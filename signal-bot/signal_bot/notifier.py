"""Telegram delivery. The bot token is read from the environment and never logged."""
from __future__ import annotations

import http.client
import json
import logging
import os
import time
import urllib.error
import urllib.request

log = logging.getLogger("signal_bot")


class NotifyError(RuntimeError):
    pass


def http_post_json(url: str, payload: dict, timeout: float = 15.0):
    """POST JSON, return (status, decoded body). Tests replace this function."""
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "algo-signal-bot/0.2"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            body = {}
        return e.code, body


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str):
        if not token or not chat_id:
            raise NotifyError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must both be set")
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"  # contains the token: never log it
        self.chat_id = chat_id

    @classmethod
    def from_env(cls) -> "TelegramNotifier":
        return cls(os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", ""))

    def send(self, text: str, retries: int = 3) -> None:
        payload = {"chat_id": self.chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        for attempt in range(retries):
            try:
                status, body = http_post_json(self._url, payload)
            except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
                log.warning("telegram network error (%s), attempt %d", type(e).__name__, attempt + 1)
                time.sleep(2 * (attempt + 1))
                continue
            if status == 200 and body.get("ok"):
                return
            if status == 429:
                wait = int(body.get("parameters", {}).get("retry_after", 5))
                log.warning("telegram rate limit, waiting %ds", wait)
                time.sleep(min(wait, 60))
                continue
            raise NotifyError(f"telegram rejected the message: HTTP {status} {body.get('description', '')}")
        raise NotifyError("telegram send failed after retries")


    def check(self) -> str:
        """Verify the token and that the bot can see the chat, without posting anything. Returns a summary."""
        base = self._url.rsplit("/", 1)[0]
        try:
            status, me = http_post_json(f"{base}/getMe", {})
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            raise NotifyError(f"cannot reach Telegram ({type(e).__name__})")
        if status != 200 or not me.get("ok"):
            raise NotifyError(f"Telegram rejected the bot token (HTTP {status}); check TELEGRAM_BOT_TOKEN")
        name = me["result"].get("username", "?")
        try:
            status, chat = http_post_json(f"{base}/getChat", {"chat_id": self.chat_id})
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            raise NotifyError(f"cannot reach Telegram ({type(e).__name__})")
        if status != 200 or not chat.get("ok"):
            raise NotifyError(f"bot @{name} cannot see chat {self.chat_id!r}: {chat.get('description', 'unknown error')}; "
                              "add the bot to the channel as an administrator")
        return f"bot @{name} can see {chat['result'].get('title') or chat['result'].get('username') or self.chat_id}"


class ConsoleNotifier:
    """Dry-run: print instead of sending."""

    def send(self, text: str, retries: int = 3) -> None:
        print("-" * 40)
        print(text)
