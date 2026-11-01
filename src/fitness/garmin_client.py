"""One Garmin login per process, restored from saved tokens where possible.

Garmin rate-limits password logins, so every script shares one client. The saved tokens
sit outside the repo; if they are missing or stale, the library falls back to the password.
"""
from pathlib import Path

from garminconnect import Garmin

from .envfile import require

TOKENS = Path.home() / ".garminconnect-fitness"
_client = None


def client() -> Garmin:
    global _client
    if _client is None:
        TOKENS.mkdir(mode=0o700, exist_ok=True)
        g = Garmin(require("GARMIN_EMAIL"), require("GARMIN_PASSWORD"))
        g.login(str(TOKENS))
        _client = g
    return _client
