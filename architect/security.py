import hmac
from .config import SETTINGS

def is_loopback(host):
    return host in ("127.0.0.1","localhost","::1")

def authorize(headers):
    token=SETTINGS.owner_token
    if not token:
        return True
    supplied=headers.get("Authorization","")
    if supplied.lower().startswith("bearer "):
        supplied=supplied[7:].strip()
    return hmac.compare_digest(supplied,token)
