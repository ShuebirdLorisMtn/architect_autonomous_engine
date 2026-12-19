"""Safe public HTTPS source reachability checks; never claim a source's assertions are true."""
import csv
import hashlib
import io
import json
import http.client
import ipaddress
import socket
import ssl
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse


MAX_BODY_BYTES = 1_500_000
MAX_REDIRECTS = 3
REQUEST_TIMEOUT = 8


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to a previously validated public IP address."""

    def __init__(self, host, ip, timeout=REQUEST_TIMEOUT):
        super().__init__(host, port=443, timeout=timeout, context=ssl.create_default_context())
        self.pinned_ip = ip

    def connect(self):
        raw = socket.create_connection((self.pinned_ip, 443), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class _PageMetadata(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts = []
        self.text_parts = []
        self.meta = {}
        self.canonical = None
        self.in_title = False
        self.skip_depth = 0
        self._skip_tags = {"script", "style", "noscript", "svg", "nav", "footer"}

    def handle_starttag(self, tag, attrs):
        values = {key.lower(): value for key, value in attrs if key}
        if tag in self._skip_tags:
            self.skip_depth += 1
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            key = (values.get("name") or values.get("property") or "").lower()
            value = values.get("content") or ""
            if key and value and key not in self.meta:
                self.meta[key] = value.strip()
        if tag == "link" and "canonical" in (values.get("rel") or "").lower():
            self.canonical = values.get("href")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in self._skip_tags and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        value = " ".join((data or "").split())
        if not value or self.skip_depth:
            return
        if self.in_title:
            self.title_parts.append(value)
        if len(self.text_parts) < 500:
            self.text_parts.append(value)

    def result(self):
        title = " ".join(self.title_parts).strip()
        description = (
            self.meta.get("description")
            or self.meta.get("og:description")
            or self.meta.get("twitter:description")
            or ""
        )
        excerpt = " ".join(self.text_parts).strip()[:1200]
        return {
            "page_title": title[:500],
            "page_description": description[:1000],
            "canonical_url": self.canonical,
            "excerpt": excerpt,
        }


class SourceVerifier:
    """Fetch a public HTTPS page safely and record reachability metadata only."""

    def __init__(self, connection_factory=None, resolver=None):
        self.connection_factory = connection_factory or _PinnedHTTPSConnection
        self.resolver = resolver or self._resolve_public_ip

    @staticmethod
    def _resolve_public_ip(host):
        records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addresses = []
        for record in records:
            address = record[4][0]
            parsed = ipaddress.ip_address(address)
            if not parsed.is_global:
                raise ValueError("Source hostname resolves to a non-public IP address")
            if address not in addresses:
                addresses.append(address)
        if not addresses:
            raise ValueError("Source hostname did not resolve to a public IP address")
        return addresses[0]

    @staticmethod
    def _validate_url(url):
        parsed = urlparse(str(url or "").strip())
        if parsed.scheme.lower() != "https":
            raise ValueError("Only public HTTPS source URLs are permitted")
        if not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Source URL must contain a valid public hostname and no credentials")
        if parsed.port not in (None, 443):
            raise ValueError("Only the standard HTTPS port is permitted")
        host = parsed.hostname.rstrip(".").lower()
        if host in {"localhost", "localhost.localdomain"}:
            raise ValueError("Localhost sources are not permitted")
        try:
            address = ipaddress.ip_address(host)
            if not address.is_global:
                raise ValueError("Non-public IP addresses are not permitted")
        except ValueError as exc:
            if "not permitted" in str(exc):
                raise
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        return host, path, parsed

    def _request(self, host, ip, path):
        connection = self.connection_factory(host, ip, timeout=REQUEST_TIMEOUT)
        try:
            connection.request(
                "GET",
                path,
                headers={
                    "Host": host,
                    "User-Agent": "TheArchitect-SourceVerifier/1.0",
                    "Accept": "text/html,application/xhtml+xml,application/json,text/csv;q=0.9,*/*;q=0.1",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                },
            )
            response = connection.getresponse()
            headers = {key.lower(): value for key, value in response.getheaders()}
            length = headers.get("content-length")
            if length:
                try:
                    if int(length) > MAX_BODY_BYTES:
                        raise ValueError("Source page exceeds the permitted response size")
                except ValueError as exc:
                    if "permitted response size" in str(exc):
                        raise
            body = response.read(MAX_BODY_BYTES + 1)
            if len(body) > MAX_BODY_BYTES:
                raise ValueError("Source page exceeds the permitted response size")
            return response.status, headers, body
        finally:
            connection.close()

    def verify_authenticated_endpoint(self, url, bearer_token):
        """Verify provider credential reachability without creating or mutating resources."""
        if not bearer_token:
            raise ValueError("Provider bearer credential is required")
        host,path,_=self._validate_url(url)
        ip=self.resolver(host)
        if not ipaddress.ip_address(ip).is_global:
            raise ValueError("Provider endpoint resolved to a non-public IP address")
        connection=self.connection_factory(host,ip,timeout=REQUEST_TIMEOUT)
        try:
            connection.request("GET",path,headers={
                "Host":host,"Authorization":"Bearer "+str(bearer_token),
                "User-Agent":"TheArchitect-SourceVerifier/1.0",
                "Accept":"application/json","Accept-Encoding":"identity",
                "Connection":"close",
            })
            response=connection.getresponse()
            body=response.read(65537)
            if len(body)>65536:
                raise ValueError("Provider verification response exceeded the permitted size")
            digest=hashlib.sha256(body).hexdigest()
            status="verified" if response.status==200 else (
                "invalid_credentials" if response.status in (401,403) else "unverified"
            )
            return {"status":status,"domain":host,"http_status":response.status,
                    "response_sha256":digest,
                    "verified_at":datetime.now(timezone.utc).isoformat(),
                    "side_effects":False}
        finally:
            connection.close()

    def verify_url(self, url):
        requested = str(url or "").strip()
        current = requested
        try:
            for redirect_count in range(MAX_REDIRECTS + 1):
                host, path, _ = self._validate_url(current)
                ip = self.resolver(host)
                if not ipaddress.ip_address(ip).is_global:
                    raise ValueError("Source hostname resolved to a non-public IP address")
                status, headers, body = self._request(host, ip, path)
                if status in (301, 302, 303, 307, 308):
                    location = headers.get("location")
                    if not location or redirect_count >= MAX_REDIRECTS:
                        raise ValueError("Source redirect limit reached or redirect target missing")
                    current = urljoin(current, location)
                    continue
                content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
                digest = hashlib.sha256(body).hexdigest()
                result = {
                    "requested_url": requested,
                    "final_url": current,
                    "domain": host,
                    "fetched_at": datetime.now(timezone.utc).isoformat(),
                    "http_status": status,
                    "content_type": content_type,
                    "content_sha256": digest,
                    "status": "http_error",
                    "page_title": "",
                    "page_description": "",
                    "canonical_url": None,
                    "excerpt": "",
                    "error": None,
                }
                if status != 200:
                    result["error"] = "Source returned HTTP " + str(status)
                    return result
                if content_type in ("application/json", "application/ld+json", "text/json"):
                    try:
                        parsed = json.loads(body.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        result["status"] = "reachable_unsupported_content_type"
                        result["error"] = "JSON response could not be parsed as a structured dataset"
                        return result
                    rows = parsed if isinstance(parsed, list) else None
                    if rows is None and isinstance(parsed, dict):
                        rows = next(
                            (value for value in parsed.values() if isinstance(value, list)),
                            None,
                        )
                    if not isinstance(rows, list) or not rows:
                        result["status"] = "reachable_unsupported_content_type"
                        result["error"] = "JSON response did not contain a non-empty record collection"
                        return result
                    sample = rows[0]
                    result.update({
                        "status": "reachable_dataset",
                        "dataset_format": "json",
                        "record_count": len(rows),
                        "field_names": sorted(str(key) for key in sample)[:100] if isinstance(sample, dict) else [],
                        "structured_records": [
                            {str(key): (value if value is None or isinstance(value,(str,int,float,bool))
                                        else json.dumps(value,sort_keys=True,default=str)) 
                             for key,value in row.items() if str(key) in sorted(str(k) for k in sample)[:50]}
                            for row in rows[:100] if isinstance(row,dict)
                        ],
                        "schema_sha256": hashlib.sha256("|".join(sorted(str(key) for key in sample)).encode()).hexdigest() if isinstance(sample,dict) else None,
                        "excerpt": json.dumps(rows[:2], ensure_ascii=False, sort_keys=True, default=str)[:1200],
                        "error": None,
                    })
                    return result
                if content_type in ("text/csv", "application/csv", "text/tab-separated-values"):
                    try:
                        delimiter = "\t" if content_type == "text/tab-separated-values" else ","
                        decoded = body.decode("utf-8-sig")
                        reader = csv.DictReader(io.StringIO(decoded), delimiter=delimiter)
                        fields = list(reader.fieldnames or [])
                        rows = list(reader)
                    except (UnicodeDecodeError, csv.Error):
                        rows, fields = [], []
                    if not fields or not rows:
                        result["status"] = "reachable_unsupported_content_type"
                        result["error"] = "Tabular response did not contain headers and at least one data row"
                        return result
                    result.update({
                        "status": "reachable_dataset",
                        "dataset_format": "tsv" if delimiter == "\t" else "csv",
                        "record_count": len(rows),
                        "field_names": fields[:100],
                        "structured_records": [
                            {str(key): str(value)[:500] for key,value in row.items() if key in fields[:50]}
                            for row in rows[:100]
                        ],
                        "schema_sha256": hashlib.sha256("|".join(fields).encode()).hexdigest(),
                        "excerpt": json.dumps(rows[:2], ensure_ascii=False, sort_keys=True)[:1200],
                        "error": None,
                    })
                    return result
                if content_type not in ("text/html", "application/xhtml+xml"):
                    result["status"] = "reachable_unsupported_content_type"
                    result["error"] = "Source is reachable, but this content type is not extracted"
                    return result
                parser = _PageMetadata()
                parser.feed(body.decode("utf-8", errors="replace"))
                result.update(parser.result())
                if result["canonical_url"]:
                    result["canonical_url"] = urljoin(current, result["canonical_url"])
                if not any((
                    result["page_title"], result["page_description"], result["excerpt"]
                )):
                    result["status"] = "reachable_no_extractable_metadata"
                    result["error"] = "The page responded but no readable title, description, or excerpt was extracted"
                else:
                    result["status"] = "reachable_metadata_only"
                    result["error"] = None
                return result
            raise ValueError("Source redirect limit reached")
        except Exception as exc:
            return {
                "requested_url": requested,
                "final_url": current,
                "domain": urlparse(current).hostname or "",
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "http_status": None,
                "content_type": None,
                "content_sha256": None,
                "status": "unreachable_or_rejected",
                "page_title": "",
                "page_description": "",
                "canonical_url": None,
                "excerpt": "",
                "error": str(exc)[:1000],
            }
