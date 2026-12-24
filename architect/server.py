import json
import logging
import os
import re
import mimetypes
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from .config import SETTINGS
from .integrations import IntegrationRegistry
from .orchestrator import AgencyManager
from .security import authorize, is_loopback
from .store import Store
from .scheduler import Scheduler
from .performance import AgentPerformanceRepository
from .business_lifecycle import calculate_profit_allocation
from .actions import ActionGateway
from .providers import (SupplierProvider, CommerceProvider, SocialProvider, DeploymentProvider, CRMProvider, GitHubRepositoryProvider, DNSProvider, HostingProvider, StripeProvider, SearchIntentProvider, DigitalFulfillmentProvider)
from .commerce import CommerceService
from .ledger import LedgerRepository
from .deployment import DeploymentService
from .observability import ObservabilityRepository
from .exit_readiness import ExitReadinessRepository
from .demand import DemandRepository
from .crm import CRMService
from .sourcing import SourcingRepository
from .finance import FinanceService
from .source_verification import SourceVerifier
from .logging_config import configure_json_logging
from urllib.parse import urlparse, parse_qs

LOG = logging.getLogger(__name__)

LOG=logging.getLogger("architect.server")

class ArchitectHTTPServer(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True

def make_handler(manager):
    manager.performance = AgentPerformanceRepository(manager.store.path)
    manager.action_gateway = ActionGateway(manager.store)
    supplier_provider = SupplierProvider()
    commerce_provider = CommerceProvider()
    deployment_provider = DeploymentProvider()
    crm_provider = CRMProvider()
    social_provider = SocialProvider()
    github_provider = GitHubRepositoryProvider()
    dns_provider = DNSProvider()
    hosting_provider = HostingProvider()
    stripe_provider = StripeProvider()
    search_intent_provider = SearchIntentProvider()
    manager.provider_adapters = {
        "supplier":supplier_provider,"commerce":commerce_provider,"deployment":deployment_provider,
        "crm":crm_provider,"social":social_provider,"github":github_provider,
        "dns":dns_provider,"hosting":hosting_provider,"stripe":stripe_provider,
        "search_intent":search_intent_provider,
    }
    manager.action_gateway.register("supplier_rfq", supplier_provider)
    manager.action_gateway.register("supplier_purchase_order", supplier_provider)
    manager.action_gateway.register("fulfill_physical", commerce_provider)
    manager.action_gateway.register("deploy_staging", deployment_provider)
    manager.action_gateway.register("production_deploy", deployment_provider)
    manager.action_gateway.register("rollback_deployment", deployment_provider)
    manager.action_gateway.register("send_transactional_email", crm_provider)
    manager.action_gateway.register("publish_content", social_provider)
    manager.action_gateway.register("paid_micro_test", social_provider)
    manager.action_gateway.register("pause_campaign", social_provider)
    manager.action_gateway.register("create_repository", github_provider)
    manager.action_gateway.register("push_repository", github_provider)
    manager.action_gateway.register("provision_dns_record", dns_provider)
    manager.action_gateway.register("delete_dns_record", dns_provider)
    manager.action_gateway.register("deploy_static_site", hosting_provider)
    manager.action_gateway.register("deploy_container", hosting_provider)
    manager.action_gateway.register("create_checkout_session", stripe_provider)
    manager.action_gateway.register("create_stripe_product", stripe_provider)
    manager.action_gateway.register("configure_stripe_webhook", stripe_provider)
    manager.action_gateway.register("setup_payment_account", stripe_provider)
    manager.action_gateway.register("fetch_search_intent", search_intent_provider)
    manager.ledger = LedgerRepository(manager.store.path)
    manager.crm = CRMService(
        manager.store.path, manager.action_gateway, manager.store,
    )
    manager.action_gateway.register("send_lifecycle_email", crm_provider)
    manager.action_gateway.register("pause_campaign", social_provider)
    manager.commerce = CommerceService(
        manager.store.path, action_gateway=manager.action_gateway,
        ledger=manager.ledger, store=manager.store, crm=manager.crm,
        digital_asset_root=os.getenv("ARCHITECT_DIGITAL_ASSET_ROOT","assets/digital"),
        digital_license_secret=os.getenv("ARCHITECT_DIGITAL_LICENSE_SECRET",""),
    )
    digital_fulfillment_provider=DigitalFulfillmentProvider(
        manager.commerce.repository,os.getenv("ARCHITECT_DIGITAL_LICENSE_SECRET",""))
    manager.provider_adapters["digital_fulfillment"]=digital_fulfillment_provider
    manager.action_gateway.register("fulfill_digital",digital_fulfillment_provider)
    manager.deployment = DeploymentService(
        manager.store.path, manager.action_gateway,
        failure_threshold=SETTINGS.policy_health_failures_before_rollback,
    )
    manager.observability = ObservabilityRepository(manager.store.path)
    manager.exit_readiness = ExitReadinessRepository(manager.store.path)
    manager.exit_readiness.crm_repository = manager.crm.repository
    manager.exit_readiness.commerce_repository = manager.commerce.repository
    manager.demand = DemandRepository(manager.store.path, manager.store, manager.action_gateway)
    manager.commerce.demand = manager.demand
    manager.sourcing = SourcingRepository(
        manager.store.path, source_verifier=SourceVerifier(),
        action_gateway=manager.action_gateway,
    )
    manager.finance = FinanceService(manager.store.path,manager.store)
    class Handler(BaseHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            self._request_started = time.monotonic()
            self.request_id = uuid.uuid4().hex
            super().__init__(*args, **kwargs)
        def end_headers(self):
            # Apply browser-facing protections consistently to HTML, JSON, downloads,
            # errors, and webhook responses. HSTS is intentionally left to the HTTPS
            # reverse proxy because this server may run on plain localhost HTTP.
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; "
                "connect-src 'self'; object-src 'none'; base-uri 'self'; "
                "frame-ancestors 'none'; form-action 'self'",
            )
            super().end_headers()

        def send_json(self,data,status=200,cors_origin=None):
            try:
                request_path=urlparse(self.path).path
                for token_route in ("/api/digital-download/","/api/unsubscribe/","/api/verify-email/"):
                    if request_path.startswith(token_route):
                        request_path=token_route+"[REDACTED]"
                        break
                manager.observability.record_request(
                    request_path, self.command, status,
                    max(0.0, (time.monotonic() - self._request_started) * 1000),
                )
            except Exception:
                LOG.exception("Could not persist request telemetry")
            body=json.dumps(data,default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            if cors_origin:
                self.send_header("Access-Control-Allow-Origin",cors_origin)
                self.send_header("Vary","Origin")
            self.end_headers()
            self.wfile.write(body)

        def require_owner(self):
            if not authorize(self.headers):
                self.send_json({"error":"Owner authorization required"},401)
                return False
            return True

        def read_raw_body(self):
            size=int(self.headers.get("Content-Length","0"))
            if size<=0 or size>1_000_000: raise ValueError("Webhook body must be between 1 byte and 1 MB")
            return self.rfile.read(size)

        def read_body(self):
            size=int(self.headers.get("Content-Length","0"))
            if size>1_000_000: raise ValueError("Request body exceeds 1 MB")
            return json.loads(self.rfile.read(size) or b"{}")

        def do_OPTIONS(self):
            request_path=urlparse(self.path).path
            if request_path.startswith("/api/public/demand/") and request_path.endswith("/events"):
                parts=request_path.strip("/").split("/")
                if len(parts)!=5:
                    self.send_response(400); self.end_headers(); return
                origin=self.headers.get("Origin","")
                try:
                    expected=manager.demand.tracking_origin(parts[3])
                except ValueError:
                    self.send_response(404); self.end_headers(); return
                if origin!=expected:
                    self.send_response(403); self.end_headers(); return
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin",expected)
                self.send_header("Vary","Origin")
                self.send_header("Access-Control-Allow-Methods","POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers","Content-Type")
                self.send_header("Access-Control-Max-Age","600")
                self.end_headers()
                return
            self.send_response(405)
            self.end_headers()

        def log_message(self, format, *args):
            message=format % args
            message=re.sub(r"(/api/(?:digital-download|unsubscribe|verify-email)/)[^/?\s]+",r"\1[REDACTED]",message)
            LOG.info(message,extra={"request_id":getattr(self,"request_id",None)})

        def do_GET(self):
            path=self.path.split("?",1)[0]
            if path.startswith("/api/digital-download/"):
                token=path.rsplit("/",1)[-1]
                try:
                    content,filename=manager.commerce.download_digital_asset(token)
                except PermissionError:
                    status=403; content=b"Digital download unavailable"; filename="download.bin"
                except (ValueError,FileNotFoundError):
                    status=404; content=b"Digital download unavailable"; filename="download.bin"
                except Exception:
                    LOG.exception("Digital download failed")
                    status=500; content=b"Digital download unavailable"; filename="download.bin"
                else:
                    status=200
                try:
                    manager.observability.record_request(
                        "/api/digital-download/[REDACTED]",self.command,status,
                        max(0.0,(time.monotonic()-self._request_started)*1000),
                    )
                except Exception:
                    LOG.exception("Could not persist digital download telemetry")
                safe_name=re.sub(r"[^A-Za-z0-9._-]","_",Path(filename).name)[:120] or "download.bin"
                self.send_response(status)
                self.send_header("Content-Type",mimetypes.guess_type(safe_name)[0] or "application/octet-stream")
                self.send_header("Content-Length",str(len(content)))
                self.send_header("Content-Disposition",'attachment; filename="'+safe_name+'"')
                self.send_header("Cache-Control","no-store")
                self.send_header("X-Content-Type-Options","nosniff")
                self.end_headers()
                self.wfile.write(content)
                return
            if path=="/":
                page=Path(__file__).resolve().parents[1]/"dashboard.html"
                data=page.read_bytes()
                self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8")
                self.send_header("Content-Length",str(len(data))); self.end_headers(); self.wfile.write(data); return
            if path.startswith("/api/unsubscribe/"):
                token=path.split("/")[-1]
                return self.send_json(manager.crm.unsubscribe(token))
            if path.startswith("/api/verify-email/"):
                token=path.split("/")[-1]
                return self.send_json(manager.crm.verify_email(token))
            if path.startswith("/api/") and not self.require_owner(): return
            if path=="/api/status": return self.send_json(manager.dashboard())
            if path=="/api/observability": return self.send_json(manager.observability.summary())
            if path=="/api/providers":
                return self.send_json({name:adapter.health() for name,adapter in manager.provider_adapters.items()})
            if path.startswith("/api/providers/") and path.endswith("/verify"):
                provider_name=path.split("/")[-2]
                adapter=manager.provider_adapters.get(provider_name)
                if not adapter: return self.send_json({"error":"Provider not found"},404)
                return self.send_json(adapter.verify_credentials())
            if path=="/api/suppliers/quotes":
                project_id=parse_qs(urlparse(self.path).query).get("project_id",[None])[0]
                if not project_id or not manager.store.project(project_id):
                    return self.send_json({"error":"A valid project_id is required"},400)
                return self.send_json(manager.sourcing.list_quotes(project_id))
            if path=="/api/crm/channel-performance":
                project_id=parse_qs(urlparse(self.path).query).get("project_id",[None])[0]
                if not project_id or not manager.store.project(project_id):
                    return self.send_json({"error":"A valid project_id is required"},400)
                return self.send_json(manager.crm.repository.channel_performance(project_id))
            if path.startswith("/api/opportunities/") and path.endswith("/demand-summary"):
                opportunity_id=path.split("/")[-2]
                return self.send_json(manager.demand.opportunity_summary(opportunity_id))
            if path=="/api/demand/experiments":
                project_id=parse_qs(urlparse(self.path).query).get("project_id",[None])[0]
                if not project_id or not manager.store.project(project_id):
                    return self.send_json({"error":"A valid project_id is required"},400)
                return self.send_json(manager.demand.list_experiments(project_id))
            if path.startswith("/api/demand/experiments/") and path.endswith("/summary"):
                experiment_id=path.split("/")[-2]
                return self.send_json(manager.demand.summary(experiment_id))
            if path=="/api/deployment-intents":
                project_id=parse_qs(urlparse(self.path).query).get("project_id",[None])[0]
                if project_id and not manager.store.project(project_id):
                    return self.send_json({"error":"Project not found"},404)
                return self.send_json(manager.deployment.repository.deployment_intents(project_id))
            if path=="/api/fulfillment-intents":
                query=parse_qs(urlparse(self.path).query)
                project_id=query.get("project_id",[None])[0]
                if project_id and not manager.store.project(project_id):
                    return self.send_json({"error":"Project not found"},404)
                unresolved_only=query.get("unresolved_only",["false"])[0].lower() in ("1","true","yes")
                return self.send_json(manager.commerce.repository.fulfillment_intents(
                    project_id,unresolved_only=unresolved_only))
            if path=="/api/ledger":
                project_id=parse_qs(urlparse(self.path).query).get("project_id",[None])[0]
                if not project_id or not manager.store.project(project_id):
                    return self.send_json({"error":"A valid project_id is required"},400)
                return self.send_json(manager.ledger.summary(project_id))
            if path=="/api/orders":
                project_id=parse_qs(urlparse(self.path).query).get("project_id",[None])[0]
                if not project_id or not manager.store.project(project_id):
                    return self.send_json({"error":"A valid project_id is required"},400)
                return self.send_json(manager.commerce.repository.list_orders(project_id))
            if path.startswith("/api/deployments/") and path.endswith("/health"):
                deployment_id=path.split("/")[-2]
                return self.send_json(manager.deployment.repository.latest_health(deployment_id) or {"status":"no_health_checks"})
            if path=="/api/controls": return self.send_json(manager.store.agency_controls())
            if path=="/api/action-audit":
                project_id=parse_qs(urlparse(self.path).query).get("project_id",[None])[0]
                return self.send_json(manager.store.action_audit_records(project_id))
            if path=="/api/action-idempotency":
                project_id=parse_qs(urlparse(self.path).query).get("project_id",[None])[0]
                return self.send_json(manager.store.action_idempotency_records(project_id))
            if path=="/api/external-action-intents":
                query=parse_qs(urlparse(self.path).query)
                project_id=query.get("project_id",[None])[0]
                if project_id and not manager.store.project(project_id):
                    return self.send_json({"error":"Project not found"},404)
                unresolved_only=query.get("unresolved_only",["true"])[0].lower() in ("1","true","yes")
                limit=query.get("limit",["200"])[0]
                try:
                    limit=int(limit)
                except (TypeError,ValueError):
                    return self.send_json({"error":"limit must be an integer"},400)
                if not 1<=limit<=500:
                    return self.send_json({"error":"limit must be between 1 and 500"},400)
                intents=manager.store.external_action_intents(
                    project_id,unresolved_only=unresolved_only,limit=limit)
                for intent in intents:
                    capability=manager.action_gateway.reconciliation_capability(intent["action_name"])
                    intent["reconciliation_supported"]=capability.get("supported") is True
                    intent["reconciliation_capability_status"]=capability.get("status","unsupported")
                return self.send_json(intents)
            if path.startswith("/api/project/") and path.endswith("/budget"):
                pid=path.split("/")[-2]
                if not manager.store.project(pid):
                    return self.send_json({"error":"Project not found"},404)
                return self.send_json(manager.store.action_budget(pid) or {"configured":False})
            if path=="/api/opportunities": return self.send_json(manager.venture.opportunities())
            if path.startswith("/api/opportunities/") and path.endswith("/market-participants"):
                oid=path.split("/")[-2]
                if not manager.venture.get_opportunity(oid):
                    return self.send_json({"error":"Opportunity not found"},404)
                return self.send_json(manager.market_participants.list_for_opportunity(oid))
            if path.startswith("/api/opportunities/") and "/evidence/" in path and path.endswith("/fetches"):
                parts = path.strip("/").split("/")
                if len(parts) != 6 or parts[3] != "evidence":
                    return self.send_json({"error":"Invalid evidence fetch history path"},400)
                return self.send_json(manager.venture.source_fetches(parts[2], parts[4]))
            if path=="/api/business-continuity":
                items=manager.business_continuity.list()
                for item in items:
                    business=manager.venture.business(item["business_id"])
                    if business and business.get("project_id"):
                        item["financials"]=manager.ledger.summary(business["project_id"])
                        item["commerce_operations"]=manager.commerce.repository.operating_summary(business["project_id"])
                        item["customer_performance"]=manager.crm.repository.customer_performance_summary(business["project_id"])
                        item["campaign_performance"]=manager.crm.repository.campaign_performance_summary(business["project_id"])
                    else:
                        item["financials"]={"status":"no_isolated_workspace"}
                        item["commerce_operations"]={"status":"no_isolated_workspace"}
                return self.send_json(items)
            if path.startswith("/api/business-continuity/") and path.endswith("/data-room"):
                bid=path.split("/")[-2]
                return self.send_json(manager.exit_readiness.build_data_room(bid))
            if path.startswith("/api/business-continuity/") and path.endswith("/exit-readiness"):
                bid=path.split("/")[-2]
                return self.send_json(manager.exit_readiness.assess(bid))
            if path.startswith("/api/business-continuity/") and path.endswith("/financial-health"):
                bid=path.split("/")[-2]
                business=manager.venture.business(bid)
                if not business or not business.get("project_id"):
                    return self.send_json({"error":"Business operating workspace not found"},404)
                ledger=manager.ledger.summary(business["project_id"])
                return self.send_json(manager.exit_readiness.financial_health(business["project_id"],ledger))
            if path.startswith("/api/business-continuity/") and path.endswith("/sops"):
                bid=path.split("/")[-2]
                return self.send_json(manager.exit_readiness.sops(bid))
            if path.startswith("/api/business-continuity/") and path.endswith("/assets"):
                bid=path.split("/")[-2]
                return self.send_json(manager.exit_readiness.assets(bid))
            if path.startswith("/api/business-continuity/") and path.endswith("/financial-allocations"):
                bid=path.split("/")[-2]
                return self.send_json(manager.business_continuity.period_allocations(bid))
            if path.startswith("/api/business-continuity/") and path.endswith("/sale-history"):
                bid=path.split("/")[-2]
                return self.send_json(manager.business_continuity.sale_history(bid))
            if path=="/api/agency-manager/board":
                return self.send_json(manager.supervisor.board())
            if path=="/api/agency-manager/opportunity-board":
                return self.send_json(manager.supervisor.opportunity_board())
            if path=="/api/work-packages":
                project_id=parse_qs(urlparse(self.path).query).get("project_id",[None])[0]
                return self.send_json(manager.work_packages.list(project_id))
            if path.startswith("/api/work-packages/") and path.endswith("/events"):
                wid=path.split("/")[-2]
                if not manager.work_packages.get(wid):
                    return self.send_json({"error":"Work package not found"},404)
                return self.send_json(manager.work_packages.events(wid))
            if path.startswith("/work-package-artifact/"):
                if not self.require_owner(): return
                wid=path.rsplit("/",1)[-1]
                package=manager.work_packages.get(wid)
                if not package:
                    return self.send_json({"error":"Work package not found"},404)
                target=manager.work_package_artifact_path(wid).resolve()
                root=(manager.workspace/"work-packages").resolve()
                try:
                    target.relative_to(root)
                except ValueError:
                    return self.send_json({"error":"Invalid artifact path"},403)
                if not target.is_file():
                    return self.send_json({"error":"Artifact not found"},404)
                data=target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type","text/markdown; charset=utf-8")
                self.send_header("Content-Length",str(len(data)))
                self.send_header("Cache-Control","no-store")
                self.send_header("X-Content-Type-Options","nosniff")
                self.end_headers()
                self.wfile.write(data)
                return
            if path=="/api/agent-performance":
                return self.send_json({"profiles": manager.performance.profiles(), "evaluations": manager.performance.evaluations(), "recognitions": manager.performance.recognitions(), "management_actions": manager.performance.management_actions()})
            if path=="/api/signals": return self.send_json(manager.venture.market_signals())
            if path=="/api/signal-investigations":
                return self.send_json(manager.venture.signal_investigation_queue())
            if path.startswith("/api/signal-investigations/") and path.endswith("/sources"):
                signal_id = path.split("/")[-2]
                return self.send_json(manager.venture.signal_investigation_sources(signal_id))
            if path.startswith("/api/signal-investigations/") and path.endswith("/events"):
                signal_id = path.split("/")[-2]
                return self.send_json(manager.venture.signal_investigation_events(signal_id))
            if path=="/api/discovery-runs": return self.send_json(manager.venture.discovery_runs())
            if path=="/api/projects": return self.send_json(manager.store.projects())
            if path=="/api/approvals": return self.send_json(manager.store.approvals())
            if path=="/api/schedules": return self.send_json(manager.store.schedules())
            if path=="/api/events": return self.send_json(manager.store.events())
            if path=="/api/integrations":
                return self.send_json([x.__dict__ for x in IntegrationRegistry().statuses()])
            if path=="/api/memories": return self.send_json(manager.store.memories())
            if path=="/api/learning": return self.send_json(manager.store.learning_records())
            if path.startswith("/api/project/") and path.endswith("/learning"):
                pid=path.split("/")[-2]
                if not manager.store.project(pid):
                    return self.send_json({"error":"Project not found"},404)
                return self.send_json(manager.store.learning_records(pid, include_agency=True))
            if path.startswith("/api/project/"):
                pid=path.rsplit("/",1)[-1]
                item=manager.detail(pid)
                return self.send_json(item if item else {"error":"Project not found"},200 if item else 404)
            if path.startswith("/artifact/"):
                if not self.require_owner(): return
                aid=path.rsplit("/",1)[-1]
                with manager.store.db() as c:
                    row=c.execute("SELECT path FROM artifacts WHERE id=?",(aid,)).fetchone()
                if not row: return self.send_json({"error":"Artifact not found"},404)
                target=Path(row["path"]).resolve()
                root=Path(manager.workspace).resolve()
                try: target.relative_to(root)
                except ValueError: return self.send_json({"error":"Invalid artifact path"},403)
                if not target.is_file(): return self.send_json({"error":"Artifact file missing"},404)
                data=target.read_bytes()
                self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8")
                self.send_header("Content-Length",str(len(data))); self.send_header("Cache-Control","no-store"); self.send_header("X-Content-Type-Options","nosniff")
                self.end_headers(); self.wfile.write(data); return
            return self.send_json({"error":"Not found"},404)

        def do_POST(self):
            request_path=urlparse(self.path).path
            public_tracking=request_path.startswith("/api/public/demand/") and request_path.endswith("/events")
            if request_path not in ("/api/webhooks/stripe", "/api/webhooks/fulfillment", "/api/webhooks/crm", "/api/webhooks/provider-receipt") and not public_tracking and not self.require_owner(): return
            try:
                if public_tracking:
                    parts=request_path.strip("/").split("/")
                    if len(parts)!=5 or parts[1]!="public" or parts[2]!="demand":
                        return self.send_json({"error":"Invalid public tracking route"},400)
                    origin=self.headers.get("Origin","")
                    expected=manager.demand.tracking_origin(parts[3])
                    if origin and origin!=expected:
                        return self.send_json({"error":"Tracking origin is not allowed"},403)
                    data=self.read_body()
                    result=manager.demand.record_public_event(
                        parts[3],data.get("tracking_token"),data.get("event_id"),
                        data.get("event_type"),data.get("source"),data.get("utm"),
                        data.get("session_id"))
                    return self.send_json(result,201,cors_origin=expected if origin else None)
                if request_path=="/api/webhooks/stripe":
                    raw=self.read_raw_body()
                    result=manager.commerce.handle_stripe_webhook(raw,self.headers.get("Stripe-Signature",""))
                    return self.send_json(result,200)
                if request_path=="/api/webhooks/fulfillment":
                    raw=self.read_raw_body()
                    signature=self.headers.get("X-Fulfillment-Signature","")
                    result=manager.commerce.handle_fulfillment_webhook(raw,signature)
                    return self.send_json(result,200)
                if request_path=="/api/webhooks/crm":
                    raw=self.read_raw_body()
                    signature=self.headers.get("X-CRM-Signature","")
                    result=manager.crm.handle_webhook(raw,signature)
                    return self.send_json(result,200)
                if request_path=="/api/webhooks/provider-receipt":
                    raw=self.read_raw_body()
                    signature=self.headers.get("X-Provider-Receipt-Signature","")
                    result=manager.commerce.handle_provider_receipt_webhook(raw,signature)
                    return self.send_json(result,200)
                data=self.read_body()
                if request_path=="/api/external-action-intents/reconcile":
                    project_id=str(data.get("project_id") or "")
                    idempotency_key=str(data.get("idempotency_key") or "")
                    if not project_id or not manager.store.project(project_id):
                        return self.send_json({"error":"A valid project_id is required"},400)
                    if not idempotency_key.strip() or len(idempotency_key)>256:
                        return self.send_json({"error":"A valid idempotency_key is required"},400)
                    result=manager.action_gateway.reconcile(project_id,idempotency_key.strip())
                    if result.get("status")=="reconciled":
                        intent=manager.store.get_external_action_intent(
                            project_id,idempotency_key.strip())
                        if intent and intent["action_name"]=="fulfill_digital":
                            provider=manager.action_gateway.adapters.get("fulfill_digital")
                            order_id=intent.get("reconciliation_context",{}).get("order_id")
                            if not provider or not order_id:
                                return self.send_json({
                                    "error":"Verified digital action is missing its local fulfillment recovery context"
                                },409)
                            result["commerce_fulfillment"]=manager.commerce.reconcile_fulfillment_intent(
                                project_id,order_id,"digital",provider)
                    return self.send_json(result,200)
                if request_path=="/api/fulfillment-intents/reconcile":
                    project_id=str(data.get("project_id") or "")
                    order_id=str(data.get("order_id") or "")
                    component=str(data.get("component") or "")
                    if not project_id or not manager.store.project(project_id):
                        return self.send_json({"error":"A valid project_id is required"},400)
                    if not order_id or component not in ("digital","physical"):
                        return self.send_json({"error":"A valid order_id and digital or physical component are required"},400)
                    if component!="digital":
                        return self.send_json({
                            "status":"unsupported",
                            "reason":"This component has no verified provider-side lookup contract; its intent remains unresolved.",
                        },409)
                    provider=manager.provider_adapters.get("digital_fulfillment")
                    if not provider:
                        return self.send_json({"error":"Local digital fulfillment adapter is unavailable"},503)
                    result=manager.commerce.reconcile_fulfillment_intent(
                        project_id,order_id,component,provider)
                    return self.send_json(result,200)
                if request_path=="/api/agent-performance/evaluations":
                    item=manager.performance.record_evaluation(
                        agent=data.get("agent"), reviewer=data.get("reviewer"),
                        period=data.get("period"), evidence_ref=data.get("evidence_ref"),
                        notes=data.get("notes"), scores=data.get("scores"),
                        outcome_verified=data.get("outcome_verified",False),
                        integrity_flag=data.get("integrity_flag",False))
                    return self.send_json(item,201)
                if request_path=="/api/agent-performance/management-actions":
                    item=manager.performance.record_management_action(
                        agent=data.get("agent"), action=data.get("action"),
                        reason=data.get("reason"), evidence_ref=data.get("evidence_ref"),
                        decided_by=data.get("decided_by"))
                    return self.send_json(item,201)
                if request_path=="/api/agent-performance/recognitions":
                    recognition_id=manager.performance.record_recognition(
                        agent=data.get("agent"), category=data.get("category"),
                        description=data.get("description"),
                        evidence_ref=data.get("evidence_ref"),
                        awarded_by=data.get("awarded_by"))
                    return self.send_json({"id":recognition_id,"status":"recorded"},201)
                if request_path=="/api/agent-performance/shared-recognitions":
                    recognition_ids=manager.performance.record_shared_recognition(
                        agents=data.get("agents"), category=data.get("category"),
                        description=data.get("description"),
                        evidence_ref=data.get("evidence_ref"),
                        awarded_by=data.get("awarded_by"))
                    return self.send_json({"ids":recognition_ids,"status":"recorded"},201)
                if request_path=="/api/crm/contacts":
                    item=manager.crm.repository.register_contact(
                        data.get("project_id"),data.get("provider_contact_id"),
                        data.get("email"),data.get("consent_status"),
                        data.get("consent_source"))
                    return self.send_json(item,201)
                if request_path.startswith("/api/crm/contacts/") and request_path.endswith("/unsubscribe-token"):
                    contact_id=request_path.split("/")[-2]
                    token=manager.crm.repository.create_unsubscribe_token(contact_id)
                    return self.send_json({"unsubscribe_url":"/api/unsubscribe/"+token})
                if request_path.startswith("/api/crm/contacts/") and request_path.endswith("/verification-token"):
                    contact_id=request_path.split("/")[-2]
                    token=manager.crm.repository.create_email_verification_token(
                        contact_id,data.get("experiment_id"))
                    return self.send_json({"verification_url":"/api/verify-email/"+token})
                if request_path.startswith("/api/crm/contacts/") and request_path.endswith("/send"):
                    contact_id=request_path.split("/")[-2]
                    result=manager.crm.send_message(
                        data.get("project_id"),contact_id,data.get("message_type"),
                        data.get("template_id"),data.get("variables",{}),
                        data.get("approval_id"),data.get("idempotency_key"),
                        data.get("approved_cost_amount",0),data.get("unsubscribe_token"))
                    return self.send_json(result,202)
                if request_path=="/api/attribution":
                    manager.crm.repository.record_touchpoint(
                        data.get("project_id"),data.get("customer_hash"),
                        data.get("source"),data.get("medium"),data.get("campaign"),
                        data.get("event_type"),data.get("source_hash"),
                        data.get("order_id"),data.get("ledger_transaction_id"),
                        data.get("net_revenue_minor",0),data.get("cost_minor",0))
                    return self.send_json({"status":"attribution_recorded"},201)
                if request_path.startswith("/api/business-continuity/") and request_path.endswith("/sops/generate"):
                    parts=request_path.strip("/").split("/")
                    if len(parts)!=5: return self.send_json({"error":"Invalid SOP generation path"},400)
                    item=manager.exit_readiness.generate_sop_from_action_history(
                        parts[2],data.get("function_key"),data.get("title"),
                        data.get("action_ids"))
                    return self.send_json(item,201)
                if request_path.startswith("/api/business-continuity/") and request_path.endswith("/sops"):
                    bid=request_path.split("/")[-2]
                    item=manager.exit_readiness.create_sop(
                        bid,data.get("title"),data.get("function_key"),
                        data.get("steps"),data.get("evidence_refs"))
                    return self.send_json(item,201)
                if request_path.startswith("/api/business-continuity/") and request_path.endswith("/sops/verify"):
                    parts=request_path.strip("/").split("/")
                    if len(parts)!=6: return self.send_json({"error":"Invalid SOP verification path"},400)
                    return self.send_json(manager.exit_readiness.verify_sop(
                        parts[4],data.get("verification_note"),verifier="owner"))
                if request_path.startswith("/api/business-continuity/") and request_path.endswith("/assets"):
                    bid=request_path.split("/")[-2]
                    item=manager.exit_readiness.add_asset(
                        bid,data.get("asset_type"),data.get("name"),data.get("identifier"),
                        data.get("evidence_ref"),data.get("ownership_status","unknown"),
                        data.get("secret_reference"))
                    return self.send_json(item,201)
                if request_path.startswith("/api/business-continuity/") and request_path.endswith("/assets/verify"):
                    parts=request_path.strip("/").split("/")
                    if len(parts)!=6: return self.send_json({"error":"Invalid asset verification path"},400)
                    return self.send_json(manager.exit_readiness.verify_asset(
                        parts[4],data.get("verification_note"),verifier="owner"))
                if request_path=="/api/infrastructure/actions":
                    result=manager.deployment.infrastructure_action(
                        data.get("project_id"),data.get("action_name"),
                        data.get("approval_id"),data.get("payload"))
                    return self.send_json(result,202)
                if request_path=="/api/suppliers/quotes":
                    item=manager.sourcing.ingest_quote(
                        project_id=data.get("project_id"),supplier_name=data.get("supplier_name"),
                        supplier_domain=data.get("supplier_domain"),source_url=data.get("source_url"),
                        quote_reference=data.get("quote_reference"),unit_cost=data.get("unit_cost"),
                        currency=data.get("currency","USD"),moq=data.get("moq"),
                        lead_time_days=data.get("lead_time_days"),sla=data.get("sla"),
                        quote_document=data.get("quote_document"),
                        quote_expires_at=data.get("quote_expires_at"))
                    return self.send_json(item,201)
                if request_path.startswith("/api/suppliers/quotes/") and request_path.endswith("/verify"):
                    quote_id=request_path.split("/")[-2]
                    return self.send_json(manager.sourcing.verify_quote(
                        quote_id,data.get("verification_note"),verifier="owner"))
                if request_path=="/api/suppliers/compare":
                    return self.send_json(manager.sourcing.compare_quotes(
                        data.get("project_id"),data.get("quote_ids")))
                if request_path=="/api/suppliers/rfq":
                    return self.send_json(manager.sourcing.dispatch_rfq(
                        data.get("project_id"),data.get("approval_id"),data.get("payload")),202)
                if request_path=="/api/finance/unit-economics":
                    return self.send_json(manager.finance.calculate_for_project(
                        data.get("project_id"),
                        selling_price=data.get("selling_price"),
                        variable_cost=data.get("variable_cost"),
                        monthly_fixed_cost=data.get("monthly_fixed_cost"),
                        customer_acquisition_cost=data.get("customer_acquisition_cost"),
                        monthly_contribution_per_customer=data.get("monthly_contribution_per_customer"),
                        evidence_refs=data.get("evidence_refs"),
                        target_cac_share=data.get("target_cac_share",1)))
                if request_path.startswith("/api/opportunities/") and request_path.endswith("/promotion-policy"):
                    parts=request_path.strip("/").split("/")
                    if len(parts)!=6 or parts[3]!="evidence":
                        return self.send_json({"error":"Invalid dataset promotion policy path"},400)
                    policy=manager.venture.configure_dataset_promotion_policy(
                        data.get("project_id"),parts[2],parts[4],
                        data.get("expected_fields"),data.get("claim_fields"),
                        data.get("min_records"),data.get("max_missing_ratio"),
                        data.get("max_outlier_ratio"),data.get("enabled",True))
                    return self.send_json(policy,201)
                if request_path.startswith("/api/opportunities/") and request_path.endswith("/promote"):
                    parts=request_path.strip("/").split("/")
                    if len(parts)!=6 or parts[3]!="evidence":
                        return self.send_json({"error":"Invalid dataset promotion path"},400)
                    result=manager.venture.promote_dataset(
                        data.get("project_id"),parts[2],parts[4],
                        data.get("source_fetch_id"),data.get("expected_fields"),
                        data.get("claim_fields"),data.get("min_records"),
                        data.get("max_missing_ratio"),data.get("max_outlier_ratio"))
                    return self.send_json(result,200)
                if request_path.startswith("/api/demand/experiments/") and request_path.endswith("/tracking-token"):
                    experiment_id=request_path.split("/")[-2]
                    token=manager.demand.rotate_tracking_token(experiment_id)
                    return self.send_json({"tracking_token":token})
                if request_path=="/api/demand/experiments":
                    item=manager.demand.create_experiment(
                        data.get("project_id"),data.get("experiment_type"),
                        data.get("landing_page_url"),data.get("opportunity_id"),
                        data.get("target_price_minor"),data.get("currency","USD"),
                        data.get("approved_test_budget_minor",0))
                    return self.send_json(item,201)
                if request_path.startswith("/api/demand/experiments/") and request_path.endswith("/events"):
                    experiment_id=request_path.split("/")[-2]
                    result=manager.demand.record_event(
                        experiment_id,data.get("event_id"),data.get("event_type"),
                        data.get("source"),data.get("utm"),data.get("session_hash"),
                        data.get("customer_hash"))
                    return self.send_json(result,201)
                if request_path.startswith("/api/demand/experiments/") and request_path.endswith("/launch"):
                    experiment_id=request_path.split("/")[-2]
                    result=manager.demand.launch_paid_test(
                        experiment_id,data.get("approval_id"),data.get("payload"))
                    return self.send_json(result,202)
                if request_path=="/api/search-intent/fetch":
                    result=manager.demand.fetch_search_intent(
                        data.get("project_id"),data.get("approval_id"),data.get("payload"))
                    return self.send_json(result,200)
                if request_path=="/api/search-intent":
                    result=manager.demand.record_search_intent(
                        data.get("project_id"),data.get("keyword"),
                        data.get("monthly_searches"),data.get("cpc_minor"),
                        data.get("currency","USD"),data.get("source_url"),
                        data.get("source_hash"))
                    return self.send_json(result,201)
                if request_path=="/api/orders":
                    item=manager.commerce.create_order(
                        project_id=data.get("project_id"), order_reference=data.get("order_reference"),
                        amount_minor=data.get("amount_minor"), currency=data.get("currency"),
                        customer_ref=data.get("customer_ref"), sku=data.get("sku"),
                        fulfillment_kind=data.get("fulfillment_kind","digital"))
                    return self.send_json(item,201)
                if request_path.startswith("/api/orders/") and request_path.endswith("/fulfill"):
                    order_id=request_path.split("/")[-2]
                    result=manager.commerce.dispatch_fulfillment(
                        data.get("project_id"),data.get("approval_id"),order_id,
                        data.get("idempotency_key"),data.get("digital_approval_id"))
                    return self.send_json(result,202)
                if request_path=="/api/deployments":
                    result=manager.deployment.deploy(
                        data.get("project_id"),data.get("approval_id"),data.get("payload"))
                    return self.send_json(result,201)
                if request_path.startswith("/api/deployments/") and request_path.endswith("/health-check"):
                    deployment_id=request_path.split("/")[-2]
                    result=manager.deployment.check_health(
                        deployment_id,data.get("smoke_url"),data.get("rollback_approval_id"))
                    return self.send_json(result,200)
                if self.path=="/api/opportunities/intake":
                    result=manager.venture.intake_opportunity(data)
                    return self.send_json(result,201)
                if self.path=="/api/business-continuity/register":
                    item=manager.business_continuity.register(data.get("business_id"),data.get("reinvestment_rate"))
                    return self.send_json(item,201)
                if self.path.startswith("/api/business-continuity/") and self.path.endswith("/request-listing-approval"):
                    bid=self.path.split("/")[-2]
                    return self.send_json(manager.business_continuity.request_listing_approval(
                        bid, data.get("details")), 201)
                if self.path.startswith("/api/business-continuity/") and self.path.endswith("/sale-status"):
                    bid=self.path.split("/")[-2]
                    return self.send_json(manager.business_continuity.update_sale_status(
                        bid, data.get("sale_status"), data.get("evidence_ref"),
                        data.get("owner_approval_ref")))
                if self.path.startswith("/api/business-continuity/") and self.path.endswith("/reinvestment-rate"):
                    bid=self.path.split("/")[-2]
                    return self.send_json(manager.business_continuity.update_reinvestment_rate(bid,data.get("reinvestment_rate")))
                if self.path.startswith("/api/business-continuity/") and self.path.endswith("/request-activation-approval"):
                    bid=self.path.split("/")[-2]
                    return self.send_json(manager.business_continuity.request_activation_approval(bid,data.get("details")),201)
                if self.path.startswith("/api/business-continuity/") and self.path.endswith("/activate"):
                    bid=self.path.split("/")[-2]
                    return self.send_json(manager.business_continuity.activate(bid,data.get("owner_approval_ref"),data.get("launch_evidence")))
                if self.path.startswith("/api/business-continuity/") and self.path.endswith("/request-sale-approval"):
                    bid=self.path.split("/")[-2]
                    return self.send_json(manager.business_continuity.request_sale_approval(bid,data.get("details")),201)
                if self.path.startswith("/api/business-continuity/") and self.path.endswith("/request-wind-down-approval"):
                    bid=self.path.split("/")[-2]
                    return self.send_json(manager.business_continuity.request_wind_down_approval(bid,data.get("details")),201)
                if self.path.startswith("/api/business-continuity/") and self.path.endswith("/complete-sale"):
                    bid=self.path.split("/")[-2]
                    return self.send_json(manager.business_continuity.complete_sale(bid,data.get("owner_approval_ref"),data.get("transfer_evidence")))
                if self.path.startswith("/api/business-continuity/") and self.path.endswith("/wind-down"):
                    bid=self.path.split("/")[-2]
                    return self.send_json(manager.business_continuity.approve_wind_down(bid,data.get("owner_approval_ref"),data.get("continuity_plan")))
                if self.path.startswith("/api/business-continuity/") and self.path.endswith("/financial-allocation"):
                    bid=self.path.split("/")[-2]
                    period=data.pop("period",None)
                    business=manager.venture.business(bid)
                    if not business or not business.get("project_id"):
                        return self.send_json({"error":"Business operating workspace not found"},404)
                    return self.send_json(manager.business_continuity.record_period_allocation(
                        bid,period,ledger_project_id=business["project_id"],**data),201)
                if self.path.startswith("/api/opportunities/") and self.path.endswith("/request-assessment-approval"):
                    oid=self.path.split("/")[-2]
                    approval=manager.request_assessment_approval(oid,data.get("assessment_id"))
                    return self.send_json({"approval_id":approval,"status":"pending"},201)
                if self.path.startswith("/api/opportunities/") and self.path.endswith("/approve-assessment"):
                    oid=self.path.split("/")[-2]
                    result=manager.approve_opportunity_assessment(
                        oid,data.get("assessment_id"),data.get("approval_id"))
                    return self.send_json(result)
                if self.path.startswith("/api/opportunities/") and self.path.endswith("/request-build-approval"):
                    oid=self.path.split("/")[-2]
                    approval=manager.request_business_build_approval(
                        oid,data.get("name"),data.get("scale_facts"),data.get("reinvestment_rate"))
                    return self.send_json({"approval_id":approval,"status":"pending"},201)
                if self.path.startswith("/api/opportunities/") and self.path.endswith("/build"):
                    oid=self.path.split("/")[-2]
                    return self.send_json(manager.build_approved_business(oid,data.get("approval_id")),201)
                if self.path.startswith("/api/opportunities/") and self.path.endswith("/plan"):
                    oid=self.path.split("/")[-2]
                    return self.send_json(manager.opportunity_planner.plan(oid),201)
                if self.path=="/api/work-packages":
                    item=manager.work_packages.create(
                        data.get("project_id"), data.get("objective"), data.get("deliverable"),
                        data.get("acceptance_criteria"), data.get("lead_agent"),
                        data.get("dependencies"), data.get("collaborators"), data.get("reviewer_agent"))
                    return self.send_json(item,201)
                if self.path.startswith("/api/work-packages/") and self.path.endswith("/execute"):
                    wid=self.path.split("/")[-2]
                    return self.send_json(manager.execute_work_package(wid),201)
                if self.path.startswith("/api/work-packages/") and self.path.endswith("/resolve-stalled"):
                    wid=self.path.split("/")[-2]
                    item=manager.work_packages.resolve_stalled(
                        wid, data.get("reason"), data.get("evidence_ref"),
                        data.get("stale_after_seconds",900), actor="agency_manager")
                    return self.send_json(item)
                if self.path.startswith("/api/work-packages/") and self.path.endswith("/reassign"):
                    wid=self.path.split("/")[-2]
                    item=manager.work_packages.reassign(
                        wid, data.get("new_lead_agent"), data.get("reason"),
                        data.get("evidence_ref"), data.get("idempotency_key"),
                        actor="agency_manager")
                    return self.send_json(item)
                if self.path.startswith("/api/work-packages/") and self.path.endswith("/retry"):
                    wid=self.path.split("/")[-2]
                    return self.send_json(manager.work_packages.retry(wid),202)
                if self.path.startswith("/api/work-packages/") and self.path.endswith("/start"):
                    wid=self.path.split("/")[-2]
                    return self.send_json(manager.work_packages.start(wid))
                if self.path.startswith("/api/work-packages/") and self.path.endswith("/submit"):
                    wid=self.path.split("/")[-2]
                    return self.send_json(manager.work_packages.submit_for_review(wid,data.get("evidence")))
                if self.path.startswith("/api/work-packages/") and self.path.endswith("/revise"):
                    wid=self.path.split("/")[-2]
                    return self.send_json(manager.work_packages.revise(wid,data.get("lead_agent"),data.get("evidence")))
                if self.path.startswith("/api/work-packages/") and self.path.endswith("/review"):
                    wid=self.path.split("/")[-2]
                    return self.send_json(manager.execute_work_package_review(wid))
                if self.path=="/api/agent-performance/evaluations":
                    item = manager.performance.record_evaluation(
                        data.get("agent"), data.get("reviewer"), data.get("period"),
                        data.get("evidence_ref"), data.get("notes"), data.get("scores"),
                        data.get("outcome_verified", False), data.get("integrity_flag", False))
                    return self.send_json(item, 201)
                if self.path=="/api/agent-performance/team-recognitions":
                    ids = manager.performance.record_shared_recognition(
                        data.get("agents"), data.get("category"), data.get("description"),
                        data.get("evidence_ref"), data.get("awarded_by"))
                    return self.send_json({"ids": ids, "contributors_credited": len(ids),
                                           "status": "shared_recognition_recorded"}, 201)
                if self.path=="/api/agent-performance/recognitions":
                    rid = manager.performance.record_recognition(
                        data.get("agent"), data.get("category"), data.get("description"),
                        data.get("evidence_ref"), data.get("awarded_by"))
                    return self.send_json({"id": rid, "status": "recorded"}, 201)
                if self.path=="/api/opportunities":
                    return self.send_json({"error":"Manual opportunity intake is disabled. Opportunities must originate from the evidence-led discovery and research pipeline."},410)
                if self.path.startswith("/api/opportunities/") and "/evidence/" in self.path and self.path.endswith("/verify-claim"):
                    parts=self.path.strip("/").split("/")
                    if (len(parts)!=6 or parts[0]!="api" or parts[1]!="opportunities"
                            or parts[3]!="evidence" or parts[5]!="verify-claim"):
                        return self.send_json({"error":"Invalid evidence claim verification path"},400)
                    result=manager.venture.verify_evidence_claim(
                        parts[2], parts[4], data.get("verification_note"), verifier="owner")
                    return self.send_json(result,201)
                if self.path.startswith("/api/opportunities/") and "/evidence/" in self.path and self.path.endswith("/verify"):
                    parts = self.path.split("/")
                    if len(parts) != 7 or parts[4] != "evidence":
                        return self.send_json({"error":"Invalid evidence verification path"},400)
                    return self.send_json(
                        manager.venture.verify_evidence_source(parts[3], parts[5]), 201
                    )
                if self.path.startswith("/api/opportunities/") and self.path.endswith("/evidence"):
                    oid=self.path.split("/")[-2]
                    eid=manager.venture.add_evidence(
                        oid, data.get("source_name"), data.get("source_url"),
                        data.get("observed_at"), data.get("claim"),
                        data.get("evidence_type", "observation"),
                        data.get("confidence", 0.5))
                    return self.send_json({"id":eid,"status":"evidence_recorded"},201)
                if self.path.startswith("/api/opportunities/") and self.path.endswith("/assess-auto"):
                    oid=self.path.split("/")[-2]
                    result=manager.run_opportunity_assessment(oid)
                    return self.send_json(result,201 if result.get("assessment") else 200)
                if self.path.startswith("/api/opportunities/") and self.path.endswith("/assess"):
                    oid=self.path.split("/")[-2]
                    result=manager.venture.assess(oid,data.get("findings",{}))
                    return self.send_json(result,201)
                # Business creation is intentionally not exposed until scoped approval records are wired.
                if self.path.startswith("/api/project/") and self.path.endswith("/run"):
                    pid=self.path.split("/")[-2]
                    return self.send_json(manager.run_project(pid,request_launch_approval=False))
                if self.path.startswith("/api/approvals/"):
                    aid=self.path.rsplit("/",1)[-1]
                    manager.store.decide_approval(aid,str(data.get("decision","")))
                    return self.send_json({"status":"updated","approval_id":aid})
                if self.path.startswith("/api/project/") and self.path.endswith("/trust"):
                    pid=self.path.split("/")[-2]
                    level=str(data.get("level",""))
                    manager.store.set_trust(pid,level)
                    return self.send_json({"status":"updated","level":level})
                if self.path=="/api/action-approvals":
                    approval_id=manager.store.request_action_approval(
                        data.get("project_id"), str(data.get("action_name","")),
                        data.get("payload"), data.get("review_summary"),
                        data.get("expires_in_hours",24))
                    return self.send_json({"approval_id":approval_id,"status":"pending"},201)
                if self.path.startswith("/api/project/") and self.path.endswith("/budget"):
                    pid=self.path.split("/")[-2]
                    budget=manager.store.configure_action_budget(
                        pid, data.get("daily_limit"), data.get("max_single_action"),
                        data.get("currency","USD"))
                    return self.send_json(budget,201)
                if self.path=="/api/controls/emergency-stop":
                    enabled=data.get("enabled")
                    controls=manager.store.set_emergency_stop(enabled, actor="owner")
                    return self.send_json({"status":"updated","controls":controls})
                if self.path=="/api/learning":
                    rid=manager.store.record_learning(
                        scope=str(data.get("scope","agency")),
                        event_type=str(data.get("event_type","experiment")),
                        trigger=data.get("trigger"), action_taken=data.get("action_taken"),
                        observed_result=data.get("observed_result"), lesson=data.get("lesson"),
                        evidence_ref=data.get("evidence_ref"),
                        evidence_class=str(data.get("evidence_class","hypothesis")),
                        project_id=data.get("project_id"))
                    return self.send_json({"id":rid,"status":"learning_recorded"},201)
                if self.path=="/api/memories":
                    mid=manager.store.remember(data.get("project_id"),str(data.get("scope","agency")),
                        str(data.get("category","lesson")),str(data.get("content","")),
                        str(data.get("evidence","")),float(data.get("confidence",0.5)))
                    return self.send_json({"id":mid},201)
                if self.path=="/api/schedules":
                    sid=manager.store.add_schedule(str(data.get("project_id","")),str(data.get("name","Periodic review")),int(data.get("interval_minutes",1440)))
                    return self.send_json({"id":sid,"status":"created"},201)
                if self.path=="/api/research/trends":
                    geo=str(data.get("geo","US"))
                    result=manager.scan_market_discovery(geo)
                    return self.send_json(result,200 if result["status"]=="success" else 503)
                return self.send_json({"error":"Not found"},404)
            except (ValueError,TypeError,KeyError) as exc:
                return self.send_json({"error":str(exc)},400)
            except Exception:
                LOG.exception("Request failed")
                return self.send_json({"error":"Internal server error; see server log"},500)

        def log_message(self,fmt,*args):
            LOG.info(json.dumps({
                "event":"http_access", "request_id":self.request_id,
                "method":self.command, "path":urlparse(self.path).path,
                "message":fmt%args,
            },sort_keys=True))
    return Handler

def main():
    import argparse
    parser=argparse.ArgumentParser(description="The Architect autonomous business workspace")
    parser.add_argument("command",nargs="?",choices=("serve","run","constitution"),default="serve")
    parser.add_argument("--host",default=SETTINGS.host)
    parser.add_argument("--port",type=int,default=SETTINGS.port)
    parser.add_argument("--name")
    parser.add_argument("--idea")
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    if args.command=="constitution":
        print("The Architect: evidence first; project isolation; no fabricated claims; explicit owner control; audit all consequential actions; never bypass permissions.")
        return
    manager=AgencyManager()
    if args.command=="run":
        if not args.name or not args.idea: parser.error("run requires --name and --idea")
        print(json.dumps(manager.create_project(args.name,args.idea),indent=2))
        return
    if not is_loopback(args.host) and not SETTINGS.allow_remote:
        parser.error("Remote binding is disabled. Set ARCHITECT_ALLOW_REMOTE=true only behind an authenticated HTTPS reverse proxy.")
    if not SETTINGS.owner_token or len(SETTINGS.owner_token) < 32:
        parser.error("Serving requires ARCHITECT_OWNER_TOKEN with at least 32 characters. Generate a unique random token and keep it private.")
    scheduler=Scheduler(manager)
    scheduler.start()
    server=ArchitectHTTPServer((args.host,args.port),make_handler(manager))
    LOG.info("The Architect dashboard is listening at http://%s:%s",args.host,args.port)
    try: server.serve_forever()
    except KeyboardInterrupt: LOG.info("Shutting down")
    finally:
        server.server_close()
        scheduler.stop()
