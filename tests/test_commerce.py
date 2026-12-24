import hashlib
import hmac
import json
import tempfile
import time
import unittest
from pathlib import Path

from architect.commerce import CommerceService, verify_stripe_signature
from architect.actions import ActionGateway
from architect.providers import StripeProvider, DigitalFulfillmentProvider
from architect.store import Store
from architect.sourcing import SourcingRepository


def stripe_signed(body, secret="stripe-test-secret", timestamp=None):
    timestamp = int(time.time()) if timestamp is None else int(timestamp)
    signed = str(timestamp).encode() + b"." + body
    signature = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return "t=" + str(timestamp) + ",v1=" + signature


def fulfillment_signed(body, secret="fulfillment-test-secret"):
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class CommerceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "commerce.db"
        self.store = Store(self.path)
        self.project = self.store.create_project("Commerce sandbox", "verified payment test")
        self.service = CommerceService(
            self.path, stripe_secret="stripe-test-secret",
            fulfillment_secret="fulfillment-test-secret", store=self.store,
        )
        self.order = self.service.create_order(
            project_id=self.project["id"], order_reference="order-001",
            amount_minor=5000, currency="USD", customer_ref="customer-hash",
            sku="digital-license-1", fulfillment_kind="digital",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_operating_summary_separates_order_pipeline_from_ledger_profit(self):
        summary=self.service.repository.operating_summary(self.project["id"])
        self.assertEqual(summary["total_orders"],1)
        self.assertEqual(summary["created_orders"],1)
        self.assertEqual(summary["provider_confirmed_orders"],0)
        self.assertEqual(summary["fulfilled_order_value"],0)
        self.assertIn("not recognized revenue or profit",summary["interpretation"])

        self.authorize()
        paid=self.stripe_event("evt-summary-paid","payment_intent.succeeded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":5000,"currency":"usd",
        })
        self.send_stripe(paid)
        summary=self.service.repository.operating_summary(self.project["id"])
        self.assertEqual(summary["provider_confirmed_orders"],1)
        self.assertEqual(summary["paid_not_fulfilling_orders"],1)
        self.assertEqual(summary["paid_not_fulfilling_value"],50.0)
        self.assertEqual(summary["fulfilled_orders"],0)
        self.assertEqual(summary["verified_provider_event_count"],2)

    def stripe_event(self, event_id, event_type, obj):
        return json.dumps({"id":event_id, "type":event_type,
                           "data":{"object":obj}}, sort_keys=True).encode()

    def send_stripe(self, body, signature=None):
        return self.service.handle_stripe_webhook(
            body, signature or stripe_signed(body)
        )

    def authorize(self):
        body = self.stripe_event("evt-auth-1", "payment_intent.amount_capturable_updated", {
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_capturable":5000,"currency":"usd",
        })
        self.send_stripe(body)


    def test_stripe_checkout_session_is_created_through_trusted_gateway(self):
        from dataclasses import replace
        from unittest.mock import patch
        class StripeTransport:
            def __init__(self):
                self.calls=[]
            def request(self,method,url,token,payload,content_type="application/json"):
                self.calls.append((method,url,payload,content_type))
                return {"id":"cs_test_123","url":"https://checkout.stripe.com/c/pay/cs_test_123"}
        self.store.set_trust(self.project["id"],"TRUSTED")
        self.store.configure_action_budget(self.project["id"],100,20,"USD")
        self.store.set_emergency_stop(False)
        gateway=ActionGateway(self.store)
        transport=StripeTransport()
        gateway.register("create_checkout_session",StripeProvider(transport=transport))
        from architect.config import SETTINGS
        policy=replace(
            SETTINGS,policy_autonomy_enabled=True,
            policy_allowed_actions=("create_checkout_session",),
            policy_max_single_action_usd=0,policy_daily_action_budget_usd=5,
            policy_approval_required_above_usd=0,
        )
        digital_root=Path(self.tmp.name)/"checkout-assets"
        digital_root.mkdir()
        (digital_root/"license.pdf").write_bytes(b"license content")
        service=CommerceService(
            self.path,action_gateway=gateway,ledger=self.service.ledger,
            stripe_secret="stripe-test-secret",fulfillment_secret="fulfillment-test-secret",
            store=self.store,digital_asset_root=digital_root,
            digital_license_secret="checkout-license-secret-32-characters",
        )
        service.register_digital_asset(self.project["id"],"digital-license","license.pdf")
        with patch("architect.actions.SETTINGS",policy):
            result=service.create_checkout_session(
                self.project["id"],None,order_reference="checkout-order-1",
                amount_minor=2500,currency="USD",customer_ref="provider-contact-1",
                sku="digital-license",product_name="Digital license",
                success_url="https://shop.example/success?session_id={CHECKOUT_SESSION_ID}",
                cancel_url="https://shop.example/cancel",
                idempotency_key="checkout-idem-1",
            )
        self.assertEqual(result["checkout_session"]["provider_session_id"],"cs_test_123")
        self.assertEqual(transport.calls[0][0],"POST")
        self.assertEqual(transport.calls[0][3],"application/x-www-form-urlencoded")
        body=json.dumps({
            "id":"evt-checkout-paid","type":"checkout.session.completed",
            "data":{"object":{
                "metadata":{"project_id":self.project["id"],"order_id":result["order"]["id"]},
                "amount_total":2500,"currency":"usd","payment_status":"paid",
            }},
        },sort_keys=True).encode()
        paid=service.handle_stripe_webhook(body,stripe_signed(body))
        self.assertEqual(paid["order"]["state"],"paid")
        self.assertEqual(
            [row["to_state"] for row in service.repository.order_transitions(result["order"]["id"])],
            ["created","authorized","paid"],
        )
        self.assertEqual(service.ledger.summary(self.project["id"])["gross_revenue"],25.0)

    def test_cumulative_partial_refunds_reconcile_only_new_delta(self):
        payment=self.stripe_event("evt-refund-payment","payment_intent.succeeded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":5000,"currency":"usd",
        })
        self.send_stripe(payment)
        first=self.stripe_event("evt-refund-partial","charge.refunded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_refunded":2000,"currency":"usd",
        })
        partial=self.send_stripe(first)
        self.assertEqual(partial["order"]["state"],"paid")
        self.assertEqual(partial["refund_reconciliation"]["new_refund_minor"],2000)
        self.assertEqual(self.service.ledger.summary(self.project["id"])["refunds"],20.0)
        final=self.stripe_event("evt-refund-final","charge.refunded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_refunded":5000,"currency":"usd",
        })
        completed=self.send_stripe(final)
        self.assertEqual(completed["order"]["state"],"refunded")
        self.assertEqual(completed["refund_reconciliation"]["new_refund_minor"],3000)
        self.assertEqual(self.service.ledger.summary(self.project["id"])["refunds"],50.0)
        repeated=self.stripe_event("evt-refund-repeat","charge.refunded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_refunded":5000,"currency":"usd",
        })
        replay=self.send_stripe(repeated)
        self.assertEqual(replay["ledger"]["status"],"no_new_refund_delta")
        self.assertEqual(self.service.ledger.summary(self.project["id"])["refunds"],50.0)
        excessive=self.stripe_event("evt-refund-excess","charge.refunded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_refunded":6000,"currency":"usd",
        })
        with self.assertRaisesRegex(ValueError,"cannot exceed the original order total"):
            self.send_stripe(excessive)

    def test_stripe_signature_requires_original_raw_bytes_and_valid_configuration(self):
        with self.assertRaisesRegex(PermissionError, "original raw request bytes"):
            verify_stripe_signature("{}", "t=1,v1=bad", "stripe-test-secret", now=1)
        with self.assertRaisesRegex(PermissionError, "header is missing or invalid"):
            verify_stripe_signature(b"{}", "", "stripe-test-secret", now=1)
        with self.assertRaisesRegex(PermissionError, "secret is not configured"):
            verify_stripe_signature(b"{}", "t=1,v1=bad", "", now=1)
        with self.assertRaisesRegex(ValueError, "non-negative integer"):
            verify_stripe_signature(b"{}", "t=1,v1=bad", "stripe-test-secret",
                                     tolerance_seconds=-1, now=1)

    def test_stripe_signature_rejects_stale_timestamp_and_forgery(self):
        body=self.stripe_event("evt-stale","payment_intent.succeeded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":5000,"currency":"usd",
        })
        stale=stripe_signed(body,timestamp=int(time.time())-1000)
        with self.assertRaisesRegex(PermissionError,"outside the permitted tolerance"):
            self.service.handle_stripe_webhook(body,stale)
        with self.assertRaisesRegex(PermissionError,"invalid"):
            self.service.handle_stripe_webhook(body,"t="+str(int(time.time()))+",v1="+"0"*64)


    def test_fulfillment_intents_replay_acceptance_and_fail_closed_when_unresolved(self):
        payload={"project_id":self.project["id"],"order_id":self.order["id"],
                 "sku":self.order["sku"],"idempotency_key":"digital-intent-1",
                 "approved_cost_amount":0,"approved_cost_currency":"USD"}
        first=self.service.repository.begin_fulfillment_intent(
            self.project["id"],self.order["id"],"digital","digital-intent-1",payload)
        self.assertEqual(first["status"],"dispatching")
        restarted=CommerceService(self.path).repository
        with self.assertRaisesRegex(RuntimeError,"outcome is unresolved"):
            restarted.begin_fulfillment_intent(
                self.project["id"],self.order["id"],"digital","digital-intent-1",payload)
        self.assertEqual(
            restarted.fulfillment_intents(self.project["id"],unresolved_only=True)[0]["status"],
            "dispatching",
        )
        accepted={"status":"digital_license_issued","fulfillment_id":"fulfillment-123"}
        restarted.complete_fulfillment_intent(
            self.project["id"],self.order["id"],"digital",accepted)
        replay=restarted.begin_fulfillment_intent(
            self.project["id"],self.order["id"],"digital","digital-intent-1",payload)
        self.assertEqual(replay,{"status":"accepted","result":accepted})
        changed=dict(payload,sku="different-sku")
        with self.assertRaisesRegex(ValueError,"conflicts"):
            restarted.begin_fulfillment_intent(
                self.project["id"],self.order["id"],"digital","digital-intent-1",changed)

    def test_provider_timeout_leaves_fulfillment_unresolved_and_prevents_duplicate_dispatch(self):
        class TimeoutGateway:
            def __init__(self): self.calls=0
            def execute(self,project_id,action,approval_id,payload):
                self.calls+=1
                raise TimeoutError("provider response timed out after dispatch")
        gateway=TimeoutGateway()
        self.service.action_gateway=gateway
        self.authorize()
        payment=self.stripe_event("evt-timeout-paid","payment_intent.succeeded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":5000,"currency":"usd",
        })
        self.send_stripe(payment)
        with self.assertRaises(TimeoutError):
            self.service.dispatch_fulfillment(
                self.project["id"],"owner-approval-timeout",self.order["id"],"timeout-key-1")
        with self.assertRaisesRegex(RuntimeError,"outcome is unresolved"):
            self.service.dispatch_fulfillment(
                self.project["id"],"owner-approval-timeout-retry",self.order["id"],"timeout-key-1")
        self.assertEqual(gateway.calls,1)
        unresolved=self.service.repository.fulfillment_intents(
            self.project["id"],unresolved_only=True)
        self.assertEqual(len(unresolved),1)
        self.assertEqual(unresolved[0]["component"],"digital")

    def test_fulfillment_acceptance_requires_stable_provider_reference(self):
        class IncompleteGateway:
            def execute(self,project_id,action,approval_id,payload):
                return {"status":"digital_license_issued"}
        self.service.action_gateway=IncompleteGateway()
        self.authorize()
        payment=self.stripe_event("evt-incomplete-fulfillment-paid","payment_intent.succeeded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":5000,"currency":"usd",
        })
        self.send_stripe(payment)
        with self.assertRaisesRegex(RuntimeError,"stable fulfillment reference"):
            self.service.dispatch_fulfillment(
                self.project["id"],"owner-approval-incomplete",self.order["id"],"incomplete-key-1")
        intents=self.service.repository.fulfillment_intents(self.project["id"])
        self.assertEqual(intents[0]["status"],"rejected")

    def test_fulfillment_idempotency_key_cannot_be_reused_for_another_component(self):
        payload={"idempotency_key":"shared-key","approved_cost_amount":0,
                 "approved_cost_currency":"USD"}
        self.service.repository.begin_fulfillment_intent(
            self.project["id"],self.order["id"],"digital","shared-key",payload)
        other=self.service.create_order(
            project_id=self.project["id"],order_reference="other-intent-order",
            amount_minor=5000,currency="USD",customer_ref="other-customer",
            sku="another-digital",fulfillment_kind="digital")
        with self.assertRaisesRegex(ValueError,"already assigned"):
            self.service.repository.begin_fulfillment_intent(
                self.project["id"],other["id"],"digital","shared-key",payload)

    def test_physical_purchase_order_requires_verified_quote_and_exact_budget(self):
        class Verifier:
            def verify_url(self,url):
                return {"status":"reachable_metadata_only","domain":"supplier.example",
                        "http_status":200,"content_sha256":"a"*64}
        sourcing=SourcingRepository(self.path,source_verifier=Verifier())
        quote=sourcing.ingest_quote(
            project_id=self.project["id"],supplier_name="Physical Supplier",
            supplier_domain="supplier.example",source_url="https://supplier.example/quote",
            quote_reference="PO-QUOTE-1",unit_cost="12.50",currency="USD",
            moq=2,lead_time_days=7,sla="Tracked delivery",
            quote_document="Verified supplier quote evidence. "*5,
        )
        sourcing.verify_quote(quote["id"],"Owner verified supplier quote")
        class CaptureGateway:
            def __init__(self): self.calls=[]
            def execute(self,project_id,action,approval_id,payload):
                self.calls.append((project_id,action,approval_id,payload))
                return {"status":"sandbox_accepted","purchase_order_id":"po-1"}
        gateway=CaptureGateway()
        service=CommerceService(
            self.path,action_gateway=gateway,stripe_secret="stripe-test-secret",
            fulfillment_secret="fulfillment-test-secret",store=self.store,
        )
        order=service.create_order(
            project_id=self.project["id"],order_reference="physical-order-1",
            amount_minor=9000,currency="USD",customer_ref="provider-contact-physical",
            sku="physical-widget",fulfillment_kind="physical",
            supplier_quote_id=quote["id"],quantity=3,
        )
        payment=self.stripe_event("evt-physical-paid","payment_intent.succeeded",{
            "metadata":{"project_id":self.project["id"],"order_id":order["id"]},
            "amount_received":9000,"currency":"usd",
        })
        service.handle_stripe_webhook(payment,stripe_signed(payment))
        result=service.dispatch_fulfillment(
            self.project["id"],"owner-approval-physical",order["id"],"po-idempotency-1"
        )
        self.assertEqual(result["status"],"sandbox_accepted")
        call=gateway.calls[0]
        self.assertEqual(call[1],"supplier_purchase_order")
        self.assertEqual(call[2],"owner-approval-physical")
        self.assertEqual(call[3]["purchase_order_total_minor"],3750)
        self.assertEqual(call[3]["quantity"],3)
        self.assertEqual(call[3]["approved_cost_amount"],37.5)
        self.assertEqual(call[3]["supplier_quote_id"],quote["id"])

    def test_physical_supplier_dispatch_passes_numeric_cost_through_action_gateway(self):
        class Verifier:
            def verify_url(self,url):
                return {"status":"reachable_metadata_only","domain":"gateway-supplier.example",
                        "http_status":200,"content_sha256":"c"*64}
        sourcing=SourcingRepository(self.path,source_verifier=Verifier())
        quote=sourcing.ingest_quote(
            project_id=self.project["id"],supplier_name="Gateway Supplier",
            supplier_domain="gateway-supplier.example",
            source_url="https://gateway-supplier.example/quote",
            quote_reference="GATEWAY-QUOTE-1",unit_cost="12.50",currency="USD",
            moq=2,lead_time_days=7,sla="Tracked delivery",
            quote_document="Owner-reviewed supplier quote. "*6,
        )
        sourcing.verify_quote(quote["id"],"Owner verified quote")
        self.store.set_trust(self.project["id"],"TRUSTED")
        self.store.configure_action_budget(self.project["id"],100,50,"USD")
        self.store.set_emergency_stop(False)
        class SupplierAdapter:
            def execute(self,payload):
                from architect.actions import gateway_execution_active
                if not gateway_execution_active():
                    raise PermissionError("ActionGateway required")
                return {"status":"accepted","purchase_order_id":"po-gateway-1"}
        gateway=ActionGateway(self.store)
        gateway.register("supplier_purchase_order",SupplierAdapter())
        service=self.service
        service.action_gateway=gateway
        order=service.create_order(
            project_id=self.project["id"],order_reference="gateway-physical-order",
            amount_minor=9000,currency="USD",customer_ref="gateway-customer",
            sku="gateway-widget",fulfillment_kind="physical",
            supplier_quote_id=quote["id"],quantity=3)
        paid=json.dumps({"id":"evt-gateway-physical-paid","type":"payment_intent.succeeded",
            "data":{"object":{"metadata":{"project_id":self.project["id"],"order_id":order["id"]},
            "amount_received":9000,"currency":"usd"}}},sort_keys=True).encode()
        service.handle_stripe_webhook(paid,stripe_signed(paid))
        supply=service.repository.supplier_quote_for_order(order["id"])
        payload={
            "project_id":self.project["id"],"order_id":order["id"],"sku":order["sku"],
            "fulfillment_kind":"physical","supplier_quote_id":supply["supplier_quote_id"],
            "supplier_name":supply["supplier_name"],"supplier_domain":supply["supplier_domain"],
            "quantity":supply["quantity"],"unit_cost_minor":supply["unit_cost_minor"],
            "purchase_order_total_minor":supply["total_cost_minor"],
            "lead_time_days":supply["lead_time_days"],"sla":supply["sla"],
            "quote_source_hash":supply["source_hash"],"currency":supply["currency"],
            "idempotency_key":"supplier-po:"+order["id"],
            "approved_cost_amount":37.5,"approved_cost_currency":supply["currency"],
        }
        approval=self.store.request_action_approval(
            self.project["id"],"supplier_purchase_order",payload,"Test exact supplier PO budget")
        self.store.decide_approval(approval,"approved")
        result=service.dispatch_fulfillment(
            self.project["id"],approval,order["id"],"ignored-caller-key")
        self.assertEqual(result["status"],"accepted")
        self.assertEqual(result["order"]["state"],"fulfilling")
        self.assertEqual(self.store.action_audit_records(self.project["id"])[0]["outcome"],"completed")

    def test_physical_order_cannot_be_created_without_verified_supplier_quote(self):
        with self.assertRaisesRegex(ValueError,"owner-verified supplier quote"):
            self.service.create_order(
                project_id=self.project["id"],order_reference="physical-no-quote",
                amount_minor=9000,currency="USD",customer_ref="provider-contact",
                sku="physical-widget",fulfillment_kind="physical",
            )


    def test_hybrid_order_requires_both_supplier_dispatch_and_digital_license_before_completion(self):
        class Verifier:
            def verify_url(self,url):
                return {"status":"reachable_metadata_only","domain":"hybrid-supplier.example",
                        "http_status":200,"content_sha256":"b"*64}
        sourcing=SourcingRepository(self.path,source_verifier=Verifier())
        quote=sourcing.ingest_quote(
            project_id=self.project["id"],supplier_name="Hybrid Supplier",
            supplier_domain="hybrid-supplier.example",
            source_url="https://hybrid-supplier.example/quote",
            quote_reference="HYBRID-QUOTE-1",unit_cost="8.00",currency="USD",
            moq=1,lead_time_days=5,sla="Tracked physical delivery",
            quote_document="Verified hybrid supplier quote. "*5,
        )
        sourcing.verify_quote(quote["id"],"Owner verified hybrid supplier quote")
        asset_root=Path(self.tmp.name)/"hybrid-assets"
        asset_root.mkdir()
        (asset_root/"guide.pdf").write_bytes(b"hybrid digital companion")
        class HybridGateway:
            def __init__(self,provider,store,project_id):
                self.provider=provider
                self.calls=[]
                store.set_trust(project_id,"TRUSTED")
                store.configure_action_budget(project_id,100,50,"USD")
                store.set_emergency_stop(False)
                self.gateway=ActionGateway(store)
                outer=self
                class DigitalAdapter:
                    def execute(self,payload):
                        return outer.provider.execute(payload)
                self.gateway.register("fulfill_digital",DigitalAdapter())
                self.store=store
                self.project_id=project_id
            def execute(self,project_id,action,approval_id,payload):
                self.calls.append((action,approval_id,payload))
                if action=="fulfill_digital":
                    approval=self.store.request_action_approval(
                        project_id,action,payload,"Test digital fulfillment approval")
                    self.store.decide_approval(approval,"approved")
                    return self.gateway.execute(project_id,action,approval,payload)
                return {"status":"purchase_order_accepted","purchase_order_id":"po-hybrid-1"}
        gateway=HybridGateway(None,self.store,self.project["id"])
        service=CommerceService(
            self.path,action_gateway=gateway,stripe_secret="stripe-test-secret",
            fulfillment_secret="fulfillment-test-secret",store=self.store,
            digital_asset_root=asset_root,
            digital_license_secret="hybrid-license-secret-32-characters",
        )
        service.register_digital_asset(
            self.project["id"],"hybrid-pack","guide.pdf",max_downloads=2
        )
        gateway.provider=DigitalFulfillmentProvider(
            service.repository,"hybrid-license-secret-32-characters"
        )
        order=service.create_order(
            project_id=self.project["id"],order_reference="hybrid-order-1",
            amount_minor=7500,currency="USD",customer_ref="hybrid-customer",
            sku="hybrid-pack",fulfillment_kind="hybrid",
            supplier_quote_id=quote["id"],quantity=2,
        )
        payment=self.stripe_event("evt-hybrid-paid","payment_intent.succeeded",{
            "metadata":{"project_id":self.project["id"],"order_id":order["id"]},
            "amount_received":7500,"currency":"usd",
        })
        service.handle_stripe_webhook(payment,stripe_signed(payment))
        result=service.dispatch_fulfillment(
            self.project["id"],"supplier-owner-approval",order["id"],"hybrid-dispatch-1"
        )
        self.assertEqual(result["status"],"hybrid_fulfillment_started")
        self.assertEqual(result["order"]["state"],"fulfilling")
        self.assertEqual([call[0] for call in gateway.calls],
                         ["supplier_purchase_order","fulfill_digital"])
        completion=json.dumps({
            "id":"evt-hybrid-physical-complete","type":"fulfillment.completed",
            "project_id":self.project["id"],"order_id":order["id"],
        },sort_keys=True).encode()
        completed=service.handle_fulfillment_webhook(
            completion,"sha256="+hmac.new(
                b"fulfillment-test-secret",completion,hashlib.sha256
            ).hexdigest()
        )
        self.assertEqual(completed["order"]["state"],"fulfilled")
        token=result["download_url"].rsplit("/",1)[-1]
        content,name=service.download_digital_asset(token)
        self.assertEqual(content,b"hybrid digital companion")
        self.assertEqual(name,"guide.pdf")

    def test_signed_payment_posts_balanced_ledger_and_replay_is_idempotent(self):
        self.authorize()
        body = self.stripe_event("evt-pay-1", "payment_intent.succeeded", {
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":5000,"currency":"usd","fee_minor":200,
        })
        result = self.send_stripe(body)
        self.assertEqual(result["order"]["state"], "paid")
        self.assertEqual(result["ledger"]["status"], "posted")
        summary = self.service.ledger.summary(self.project["id"])
        self.assertEqual(summary["gross_revenue"], 50.0)
        self.assertEqual(summary["verified_expenses_and_fees"], 2.0)
        self.assertEqual(summary["cash_balance"], 48.0)
        replay = self.send_stripe(body)
        self.assertEqual(replay["status"], "duplicate")
        self.assertEqual(replay["ledger"]["status"], "duplicate")
        self.assertEqual(self.service.ledger.summary(self.project["id"])["verified_transaction_count"], 1)
        self.assertEqual(
            [row["to_state"] for row in self.service.repository.order_transitions(self.order["id"])],
            ["created","authorized","paid"],
        )
        lessons=self.store.learning_records(project_id=self.project["id"],include_agency=False)
        self.assertTrue(any(item["evidence_class"]=="verified_fact" and
                            item["evidence_ref"]==result["ledger"]["transaction_id"]
                            for item in lessons))

    def test_forged_signature_and_stale_timestamp_are_rejected(self):
        body = self.stripe_event("evt-forged", "order.authorized", {
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
        })
        with self.assertRaisesRegex(PermissionError, "signature is invalid"):
            self.send_stripe(body, "t=" + str(int(time.time())) + ",v1=bad")
        stale = int(time.time()) - 1000
        with self.assertRaisesRegex(PermissionError, "outside the permitted tolerance"):
            self.send_stripe(body, stripe_signed(body, timestamp=stale))
        self.assertEqual(self.service.repository.get_order(self.order["id"])["state"], "created")

    def test_amount_mismatch_does_not_advance_order(self):
        self.authorize()
        body = self.stripe_event("evt-wrong-amount", "payment_intent.succeeded", {
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":4999,"currency":"usd",
        })
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.send_stripe(body)
        self.assertEqual(self.service.repository.get_order(self.order["id"])["state"], "authorized")
        self.assertEqual(self.service.ledger.summary(self.project["id"])["verified_transaction_count"], 0)

    def test_fulfillment_requires_paid_then_moves_through_states(self):
        self.authorize()
        payment = self.stripe_event("evt-pay-2", "payment_intent.succeeded", {
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":5000,"currency":"usd",
        })
        self.send_stripe(payment)
        for event_type, expected in (("fulfillment.started","fulfilling"),
                                     ("fulfillment.completed","fulfilled")):
            body = json.dumps({"id":"ful-"+expected,"type":event_type,
                               "project_id":self.project["id"],"order_id":self.order["id"]}).encode()
            result = self.service.handle_fulfillment_webhook(body, fulfillment_signed(body))
            self.assertEqual(result["order"]["state"], expected)

    def test_invalid_transition_and_forged_fulfillment_signature_are_rejected(self):
        body = json.dumps({"id":"ful-bad","type":"fulfillment.completed",
                           "project_id":self.project["id"],"order_id":self.order["id"]}).encode()
        with self.assertRaisesRegex(ValueError, "Invalid order transition"):
            self.service.handle_fulfillment_webhook(body, fulfillment_signed(body))
        with self.assertRaisesRegex(ValueError, "Invalid fulfillment"):
            self.service.handle_fulfillment_webhook(body, "sha256=bad")


    def test_signed_provider_receipt_reconciles_expense_only(self):
        body=json.dumps({
            "id":"receipt-event-1","project_id":self.project["id"],
            "data":{"object":{
                "amount_minor":1250,"currency":"usd",
                "expense_category":"hosting",
            }},
        },sort_keys=True).encode()
        result=self.service.handle_provider_receipt_webhook(
            body,fulfillment_signed(body)
        )
        self.assertEqual(result["ledger"]["status"],"posted")
        summary=self.service.ledger.summary(self.project["id"])
        self.assertEqual(summary["verified_expenses_and_fees"],12.5)
        self.assertEqual(summary["gross_revenue"],0)

    def test_ledger_entries_are_immutable(self):
        self.authorize()
        body = self.stripe_event("evt-pay-3", "payment_intent.succeeded", {
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":5000,"currency":"usd",
        })
        self.send_stripe(body)
        with self.service.ledger.db() as db:
            with self.assertRaises(Exception):
                db.execute("UPDATE ledger_entries SET debit_minor=0")


    def test_local_digital_fulfillment_reconciles_only_exact_intent(self):
        import hashlib
        import json
        from architect.providers import DigitalFulfillmentProvider
        asset_root=Path(self.tmp.name)/"digital-assets"
        asset_root.mkdir()
        (asset_root/"license.pdf").write_bytes(b"verified license content")
        service=CommerceService(
            self.path,ledger=self.service.ledger,store=self.store,
            digital_asset_root=asset_root,
            digital_license_secret="local-license-secret-with-at-least-32",
        )
        service.register_digital_asset(self.project["id"],self.order["sku"],"license.pdf")
        self.authorize()
        paid=self.stripe_event("evt-local-license-paid","payment_intent.succeeded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":5000,"currency":"usd",
        })
        self.send_stripe(paid)
        payload={
            "project_id":self.project["id"],"order_id":self.order["id"],
            "sku":self.order["sku"],"fulfillment_kind":"digital",
            "idempotency_key":"local-license-key-1",
            "approved_cost_amount":0,"approved_cost_currency":"USD",
        }
        digest=hashlib.sha256(
            json.dumps(payload,sort_keys=True,separators=(",",":"),default=str).encode()
        ).hexdigest()
        self.store.set_trust(self.project["id"],"TRUSTED")
        self.store.configure_action_budget(self.project["id"],100,50,"USD")
        self.store.set_emergency_stop(False)
        gateway=ActionGateway(self.store)
        provider=DigitalFulfillmentProvider(service.repository,service.digital_license_secret)
        class LostProviderResponse:
            key="digital_fulfillment"
            def execute(self,request_payload):
                provider.execute(request_payload)
                raise TimeoutError("simulated provider response loss after local license issuance")
            def reconciliation_descriptor(self,request_payload):
                return provider.reconciliation_descriptor(request_payload)
            def reconciliation_capability(self):
                return provider.reconciliation_capability()
            def reconcile(self,intent):
                return provider.reconcile(intent)
        gateway.register("fulfill_digital",LostProviderResponse())
        service.action_gateway=gateway
        approval=self.store.request_action_approval(
            self.project["id"],"fulfill_digital",payload,"recover a simulated lost local response")
        self.store.decide_approval(approval,"approved")
        with self.assertRaisesRegex(TimeoutError,"simulated provider response loss"):
            service.dispatch_fulfillment(
                self.project["id"],approval,self.order["id"],payload["idempotency_key"])
        intent=service.repository.get_fulfillment_intent(
            self.project["id"],self.order["id"],"digital")
        self.assertEqual(intent["status"],"dispatching")
        dispatching_intent=dict(intent)
        reconciled=service.reconcile_fulfillment_intent(
            self.project["id"],self.order["id"],"digital",provider)
        self.assertEqual(reconciled["status"],"reconciled")
        issued_id=reconciled["result"]["fulfillment_id"]
        self.assertIn("/api/digital-download/",reconciled["result"]["download_url"])
        with self.assertRaisesRegex(PermissionError,"does not match the issued license"):
            service.repository.digital_download_token(
                issued_id,"different-signing-secret-with-32-characters"
            )
        self.assertEqual(
            service.repository.get_fulfillment_intent(
                self.project["id"],self.order["id"],"digital")["status"],
            "accepted",
        )
        self.assertTrue(provider.health()["reconciliation"]["supported"])
        gateway_result=gateway.reconcile(self.project["id"],payload["idempotency_key"])
        self.assertEqual(gateway_result["status"],"reconciled")
        self.assertEqual(gateway_result["provider"],"digital_fulfillment")
        self.assertEqual(gateway_result["provider_resource_ref"],issued_id)
        external_intent=self.store.external_action_intents(
            self.project["id"],idempotency_key=payload["idempotency_key"])[0]
        self.assertEqual(external_intent["status"],"dispatching")
        self.assertEqual(external_intent["reconciliation_status"],"verified")
        with self.assertRaisesRegex(ValueError,"does not exactly match"):
            provider.reconcile(dict(dispatching_intent,idempotency_key="wrong-key"))
        with self.assertRaisesRegex(ValueError,"does not exactly match"):
            provider.reconcile(dict(dispatching_intent,payload_hash="b"*64))

    def test_legacy_local_license_without_fingerprint_is_not_reconciled(self):
        import hashlib
        import json
        from architect.providers import DigitalFulfillmentProvider
        asset_root=Path(self.tmp.name)/"legacy-assets"
        asset_root.mkdir()
        (asset_root/"license.pdf").write_bytes(b"legacy license content")
        service=CommerceService(
            self.path,ledger=self.service.ledger,store=self.store,
            digital_asset_root=asset_root,
            digital_license_secret="legacy-license-secret-with-at-least-32",
        )
        service.register_digital_asset(self.project["id"],self.order["sku"],"license.pdf")
        self.authorize()
        paid=self.stripe_event("evt-legacy-license-paid","payment_intent.succeeded",{
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
            "amount_received":5000,"currency":"usd",
        })
        self.send_stripe(paid)
        legacy=service.repository.issue_digital_fulfillment(
            self.project["id"],self.order["id"],service.digital_license_secret,
        )
        provider=DigitalFulfillmentProvider(service.repository,service.digital_license_secret)
        intent={
            "status":"dispatching","component":"digital",
            "project_id":self.project["id"],"order_id":self.order["id"],
            "idempotency_key":"legacy-key","payload_hash":"a"*64,
        }
        self.assertTrue(legacy["fulfillment_id"])
        self.assertIsNone(provider.reconcile(intent))



    def test_digital_fulfillment_schema_migrates_legacy_database_before_recreating_trigger(self):
        import sqlite3
        legacy_path=Path(self.tmp.name)/"legacy-commerce.db"
        connection=sqlite3.connect(legacy_path)
        connection.executescript("""
            CREATE TABLE digital_fulfillments(
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, order_id TEXT NOT NULL,
                asset_id TEXT NOT NULL, token_hash TEXT NOT NULL, expires_at TEXT NOT NULL,
                downloads_remaining INTEGER NOT NULL, created_at TEXT NOT NULL,
                UNIQUE(project_id,order_id)
            );
            CREATE TRIGGER constrain_digital_fulfillment_update
            BEFORE UPDATE ON digital_fulfillments
            WHEN NEW.id!=OLD.id OR NEW.project_id!=OLD.project_id
              OR NEW.downloads_remaining!=OLD.downloads_remaining-1
            BEGIN SELECT RAISE(ABORT,'legacy trigger'); END;
        """)
        connection.close()
        migrated=CommerceService(legacy_path).repository
        with migrated.db() as db:
            columns={row["name"] for row in db.execute("PRAGMA table_info(digital_fulfillments)")}
            self.assertIn("idempotency_key",columns)
            self.assertIn("request_hash",columns)
            db.execute(
                "INSERT INTO digital_fulfillments("
                "id,project_id,order_id,asset_id,token_hash,expires_at,downloads_remaining,created_at"
                ") VALUES(?,?,?,?,?,?,?,?)",
                ("legacy-id","legacy-project","legacy-order","legacy-asset",
                 "a"*64,"2099-01-01T00:00:00+00:00",3,"2026-01-01T00:00:00+00:00"),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    "UPDATE digital_fulfillments SET idempotency_key='tampered' WHERE id='legacy-id'"
                )


    def test_digital_fulfillment_reconciliation_requires_signing_secret(self):
        from architect.providers import DigitalFulfillmentProvider
        unavailable=DigitalFulfillmentProvider(self.service.repository,"")
        available=DigitalFulfillmentProvider(
            self.service.repository,"configured-digital-license-secret-32-chars")
        self.assertFalse(unavailable.reconciliation_capability()["supported"])
        self.assertEqual(unavailable.reconciliation_capability()["status"],"not_configured")
        self.assertTrue(available.reconciliation_capability()["supported"])



if __name__ == "__main__":
    unittest.main()
