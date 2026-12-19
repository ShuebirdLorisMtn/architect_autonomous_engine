"""Conservative hostname grouping for independent-source checks."""
from urllib.parse import urlparse


_SPECIAL_SECOND_LEVEL_SUFFIXES = {
    "ac.uk", "co.uk", "gov.uk", "ltd.uk", "me.uk", "net.uk", "org.uk", "plc.uk",
    "asn.au", "com.au", "edu.au", "gov.au", "id.au", "net.au", "org.au",
    "co.nz", "net.nz", "org.nz", "ac.nz", "govt.nz",
    "co.jp", "ne.jp", "or.jp", "ac.jp", "go.jp",
    "co.in", "firm.in", "net.in", "org.in", "gen.in", "ind.in",
    "com.br", "net.br", "org.br", "gov.br",
    "com.mx", "org.mx", "gob.mx",
    "co.za", "org.za", "net.za", "gov.za",
    "com.sg", "org.sg", "net.sg", "gov.sg",
    "com.hk", "org.hk", "net.hk", "gov.hk",
    "com.tw", "org.tw", "net.tw", "gov.tw",
}


def registrable_domain(value):
    """Collapse ordinary subdomains; handle common multi-label public suffixes."""
    raw = str(value or "").strip()
    parsed = urlparse(raw if "://" in raw else "//" + raw)
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or any(character.isspace() for character in host):
        return ""
    if host == "localhost" or all(part.isdigit() for part in host.split(".")):
        return host
    labels = [part for part in host.split(".") if part]
    if len(labels) <= 2:
        return host
    suffix2 = ".".join(labels[-2:])
    if suffix2 in _SPECIAL_SECOND_LEVEL_SUFFIXES:
        return ".".join(labels[-3:])
    return suffix2
