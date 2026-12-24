"""Environment-configured provider clients. All write operations require ActionGateway context."""
import hashlib
import http.client
import json
import os
from urllib.parse import urlencode, urlparse, urlunparse

from .actions import gateway_execution_active
from .source_verification import SourceVerifier, _PinnedHTTPSConnection


class ProviderNotConfigured(RuntimeError):
    pass


class ProviderTransportError(RuntimeError):
    pass


class ProviderReconciliationUnsupported(RuntimeError):
    """Raised when an adapter has no verified provider-side lookup contract."""
    pass


def _form_fields(value, prefix=""):
    fields = []
    if isinstance(value, dict):
        for key, item in value.items():
            name = (prefix + "[" + str(key) + "]") if prefix else str(key)
            fields.extend(_form_fields(item, name))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            fields.extend(_form_fields(item, prefix + "[" + str(index) + "]"))
    elif value is not None:
        fields.append((prefix, str(value).lower() if isinstance(value,bool) else str(value)))
    return fields


class SandboxTransport:
    """Deterministic transport for CI; it never performs network or provider actions."""
    def __init__(self):
        self.calls = []

    def request(self, method, url, token, payload, content_type="application/json"):
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
        result = {
            "status": "sandbox_accepted",
            "id": "sandbox-" + digest[:16],
            "method": method,
            "request_hash": digest,
            "idempotency_key": payload.get("idempotency_key"),
        }
        self.calls.append({"method":method,"url":url,"request_hash":digest,"result":result})
        return result

    def post(self, url, token, payload):
        return self.request("POST",url,token,payload)


class PinnedProviderTransport:
    """HTTPS provider transport pinned to a public DNS result; redirects are rejected."""
    def request(self, method, url, token, payload, content_type="application/json"):
        host, path, parsed = SourceVerifier._validate_url(url)
        ip = SourceVerifier._resolve_public_ip(host)
        if parsed.query:
            path += "?" + parsed.query
        idempotency_key = str(payload.get("idempotency_key") or "")
        provider_payload = {
            key:value for key,value in payload.items()
            if key not in {"api_path","operation","idempotency_key","approved_cost_amount",
                           "approved_cost_currency","project_id"}
        }
        if content_type == "application/x-www-form-urlencoded":
            body = urlencode(_form_fields(provider_payload), doseq=True).encode("utf-8")
        else:
            body = json.dumps(provider_payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
        headers = {
                "Host": host,
                "Authorization": "Bearer " + token,
                "Content-Type": content_type,
                "Accept": "application/json",
                "User-Agent": "TheArchitect-Provider/1.0",
                "Connection": "close",
            }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        connection = _PinnedHTTPSConnection(host, ip, timeout=8)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read(1_500_001)
            if len(raw) > 1_500_000:
                raise ProviderTransportError("Provider response exceeded the permitted size")
            if response.status < 200 or response.status >= 300:
                raise ProviderTransportError("Provider returned HTTP " + str(response.status))
            if not raw:
                raise ProviderTransportError(
                    "Provider returned an empty success response; explicit acceptance and a resource reference cannot be verified"
                )
            try:
                result=json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise ProviderTransportError("Provider response was not valid JSON")
            if not isinstance(result,dict):
                raise ProviderTransportError("Provider response must be a JSON object with an explicit resource reference")
            return result
        finally:
            connection.close()

    def post(self, url, token, payload):
        return self.request("POST",url,token,payload)


class ProviderAdapter:
    key = "provider"
    content_type = "application/json"

    def __init__(self, transport=None, endpoint_env=None, token_env=None):
        self.transport = transport
        prefix = "ARCHITECT_" + self.key.upper()
        self.endpoint_env = endpoint_env or prefix + "_API_URL"
        self.token_env = token_env or prefix + "_API_TOKEN"

    verify_path = "health"

    def method_for_action(self, payload):
        return "POST"

    def verify_credentials(self, verifier=None):
        if isinstance(self.transport,SandboxTransport):
            return {"status":"sandbox_verified","provider":self.key,"side_effects":False}
        base_url=os.getenv(self.endpoint_env,"").strip()
        token=os.getenv(self.token_env,"")
        if not base_url or not token:
            return {"status":"not_configured","provider":self.key,"side_effects":False}
        path=os.getenv("ARCHITECT_"+self.key.upper()+"_VERIFY_PATH",self.verify_path)
        endpoint=self._endpoint(base_url,path)
        verifier=verifier or SourceVerifier()
        result=verifier.verify_authenticated_endpoint(endpoint,token)
        return {**result,"provider":self.key}

    def reconciliation_capability(self):
        """Describe lookup support without implying that credentials or network access prove it."""
        return {
            "supported": False,
            "status": "unsupported",
            "reason": "This adapter has no provider-specific, authenticated resource-lookup contract.",
        }

    def reconcile(self, intent):
        """Fail closed: never infer provider state from a local intent or submission response."""
        if not isinstance(intent, dict):
            raise ValueError("A persisted intent object is required for reconciliation")
        raise ProviderReconciliationUnsupported(
            self.key + " does not implement provider-side reconciliation; the intent must remain unresolved"
        )

    def health(self):
        if isinstance(self.transport, SandboxTransport):
            return {
                "status":"sandbox","provider":self.key,"network_enabled":False,
                "connectivity_verified":False,
                "reconciliation":self.reconciliation_capability(),
            }
        endpoint_configured=bool(os.getenv(self.endpoint_env))
        credential_configured=bool(os.getenv(self.token_env))
        configured=endpoint_configured and credential_configured
        return {
            "status":"configured" if configured else "not_configured",
            "provider":self.key,
            "endpoint_configured":endpoint_configured,
            "credential_configured":credential_configured,
            "network_enabled":configured,
            "connectivity_verified":False,
            "reconciliation":self.reconciliation_capability(),
        }

    def _endpoint(self, base_url, api_path):
        if not api_path:
            return base_url
        if not isinstance(api_path,str) or api_path.startswith("//") or "://" in api_path:
            raise ValueError("Provider API path must be a relative path")
        segments = api_path.strip("/").split("/")
        if any(segment in (".","..") for segment in segments):
            raise ValueError("Provider API path traversal is not permitted")
        parsed = urlparse(base_url)
        path = parsed.path.rstrip("/") + "/" + "/".join(segments)
        return urlunparse((parsed.scheme,parsed.netloc,path,"","",""))

    def execute(self, payload):
        if not gateway_execution_active():
            raise PermissionError("Provider side effects must be invoked through ActionGateway")
        if not isinstance(payload,dict):
            raise ValueError("Provider payload must be an object")
        body = dict(payload)
        api_path = body.pop("api_path",None)
        endpoint = "sandbox://" + self.key
        token = ""
        if self.transport is not None:
            if api_path:
                self._endpoint("https://sandbox.invalid",api_path)
        else:
            endpoint = os.getenv(self.endpoint_env,"").strip()
            token = os.getenv(self.token_env,"")
            if not endpoint or not token:
                raise ProviderNotConfigured(self.key+" provider endpoint and token must be configured")
            endpoint = self._endpoint(endpoint,api_path)
        method = self.method_for_action(payload)
        if method not in ("POST","PUT","PATCH","DELETE"):
            raise ValueError("Provider HTTP method is not permitted")
        if self.transport is not None:
            if hasattr(self.transport,"request"):
                return self.transport.request(method,endpoint,token,body,self.content_type)
            return self.transport.post(endpoint,token,body)
        return PinnedProviderTransport().request(method,endpoint,token,body,self.content_type)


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


class GitHubRepositoryProvider(ProviderAdapter):
    key = "github"
    verify_path = "user"
    def method_for_action(self,payload):
        return "PUT" if payload.get("operation") == "push_repository" else "POST"


class DNSProvider(ProviderAdapter):
    key = "dns"
    verify_path = "user/tokens/verify"
    def method_for_action(self,payload):
        return "DELETE" if payload.get("operation") == "delete_dns_record" else "POST"


class HostingProvider(ProviderAdapter):
    key = "hosting"
    verify_path = "v1/services"


class StripeProvider(ProviderAdapter):
    key = "stripe"
    verify_path = "v1/account"
    content_type = "application/x-www-form-urlencoded"


class DigitalFulfillmentProvider:
    """Local license issuer with exact, read-only reconciliation against its own database."""
    def __init__(self, commerce_repository, signing_secret):
        self.repository=commerce_repository
        self.signing_secret=signing_secret or ""

    def reconciliation_capability(self):
        configured=len(self.signing_secret)>=32
        return {
            "supported": configured,
            "status": "local_lookup" if configured else "not_configured",
            "reason": (
                "A license can be independently located by project, order, idempotency key and request fingerprint in the local fulfillment database."
                if configured else
                "The digital-license signing secret must be configured to complete and verify local license recovery."
            ),
            "external_provider": False,
        }

    def health(self):
        return {
            "status":"configured" if len(self.signing_secret)>=32 else "not_configured",
            "provider":"digital_fulfillment",
            "side_effects":"local_license_issuance",
            "reconciliation":self.reconciliation_capability(),
        }

    def execute(self, payload):
        if not gateway_execution_active():
            raise PermissionError("Provider side effects must be invoked through ActionGateway")
        if len(self.signing_secret)<32:
            raise RuntimeError("ARCHITECT_DIGITAL_LICENSE_SECRET must contain at least 32 characters")
        if not isinstance(payload,dict):
            raise ValueError("Digital fulfillment payload must be an object")
        request_hash=hashlib.sha256(
            json.dumps(payload,sort_keys=True,separators=(",",":"),default=str).encode()
        ).hexdigest()
        return self.repository.issue_digital_fulfillment(
            str(payload.get("project_id") or ""),str(payload.get("order_id") or ""),
            self.signing_secret,str(payload.get("idempotency_key") or ""),request_hash
        )

    def reconciliation_descriptor(self, payload):
        if not isinstance(payload,dict):
            raise ValueError("Digital fulfillment payload must be an object")
        order_id=str(payload.get("order_id") or "").strip()
        if not order_id:
            raise ValueError("Digital fulfillment reconciliation requires an order_id")
        return {"component":"digital","order_id":order_id}

    def reconcile(self, intent):
        """Return a result only when the exact local license matches the persisted intent."""
        if not isinstance(intent,dict):
            raise ValueError("A persisted fulfillment intent is required")
        if len(self.signing_secret)<32:
            raise RuntimeError("Digital license signing secret must be configured before recovery")
        result=self.repository.reconcile_digital_fulfillment(intent)
        if result is not None:
            self.repository.digital_download_token(result["fulfillment_id"],self.signing_secret)
        return result


class SearchIntentProvider(ProviderAdapter):
    key = "search_intent"
