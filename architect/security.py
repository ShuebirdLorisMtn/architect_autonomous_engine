"""Fail-closed owner authentication helpers."""
import hmac

from .config import SETTINGS


def is_loopback(host):
    return host in ("127.0.0.1", "localhost", "::1")


def authorize(headers):
    """Require a configured owner token and a matching Bearer credential."""
    token = SETTINGS.owner_token
    if not isinstance(token, str) or len(token) < 32:
        return False
    supplied = headers.get("Authorization", "")
    if not isinstance(supplied, str) or not supplied.lower().startswith("bearer "):
        return False
    supplied = supplied[7:].strip()
    return bool(supplied) and hmac.compare_digest(supplied, token)
