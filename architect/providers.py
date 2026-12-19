"""Environment-configured provider clients. Outbound calls are gateway-context restricted."""
import hashlib
import http.client
import json
import os
from urllib.parse import urlparse

from .actions import gateway_execution_active
from .source_verification import SourceVerifier, _PinnedHTTPSConnection


class ProviderNotConfigured(RuntimeError):
    pass


class ProviderTransportError(RuntimeError):
    pass


class SandboxTransport:
    """Deterministic transport for CI; it never performs network or provider actions."""
    def __init__(self):
        self.calls = []

    def post(self, url, token, payload):
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
        result = {
            "status": "sandbox_accepted",
            "request_hash": digest,
            "idempotency_key": payload.get("idempotency_key"),
        }
        self.calls.append({"url": url, "request_hash": digest, "result": result})
        return result


class PinnedProviderTransport:
    """POST JSON over HTTPS to a DNS-validated, pinned public provider IP; redirects are rejected."""
    def post(self, url, token, payload):
        host, path, parsed = SourceVerifier._validate_url(url)
        ip = SourceVerifier._resolve_public_ip(host)
        if parsed.query:
            path += "?" + parsed.query
        body = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
        connection = _PinnedHTTPSConnection(host, ip, timeout=8)
        try:
            connection.request("POST", path, body=body, headers={
                "Host": host,
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "TheArchitect-Provider/1.0",
                "Connection": "close",
            })
            response = connection.getresponse()
            raw = response.read(1_500_001)
            if len(raw) > 1_500_000:
                raise ProviderTransportError("Provider response exceeded the permitted size")
            if response.status < 200 or response.status >= 300:
                raise ProviderTransportError("Provider returned HTTP " + str(response.status))
            try:
                return json.loads(raw.decode("utf-8")) if raw else {"status": "accepted"}
            except (UnicodeDecodeError, ValueError):
                raise ProviderTransportError("Provider response was not valid JSON")
        finally:
            connection.close()


class ProviderAdapter:
    key = "provider"

    def __init__(self, transport=None, endpoint_env=None, token_env=None):
        self.transport = transport
        prefix = "ARCHITECT_" + self.key.upper()
        self.endpoint_env = endpoint_env or prefix + "_API_URL"
        self.token_env = token_env or prefix + "_API_TOKEN"

    def health(self):
        if isinstance(self.transport, SandboxTransport):
            return {"status": "sandbox", "provider": self.key, "network_enabled": False}
        configured = bool(os.getenv(self.endpoint_env) and os.getenv(self.token_env))
        return {
            "status": "configured" if configured else "not_configured",
            "provider": self.key,
            "endpoint_configured": bool(os.getenv(self.endpoint_env)),
            "credential_configured": bool(os.getenv(self.token_env)),
            "network_enabled": configured,
        }

    def execute(self, payload):
        if not gateway_execution_active():
            raise PermissionError("Provider side effects must be invoked through ActionGateway")
        if not isinstance(payload, dict):
            raise ValueError("Provider payload must be an object")
        if self.transport is not None:
            return self.transport.post("sandbox://" + self.key, "", payload)
        endpoint, token = os.getenv(self.endpoint_env, "").strip(), os.getenv(self.token_env, "")
        if not endpoint or not token:
            raise ProviderNotConfigured(self.key + " provider endpoint and token must be configured")
        return PinnedProviderTransport().post(endpoint, token, payload)


class SupplierProvider(ProviderAdapter):
    key = "supplier"


class CommerceProvider(ProviderAdapter):
    key = "commerce"


class SocialProvider(ProviderAdapter):
    key = "social"


class DeploymentProvider(ProviderAdapter):
    key = "deployment"


class CRMProvider(ProviderAdapter):
    key = "crm"
