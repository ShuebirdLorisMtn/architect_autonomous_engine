import hashlib
import hmac
import json
import tempfile
import unittest
from pathlib import Path

from architect.actions import ActionGateway
from architect.commerce import CommerceService
from architect.crm import CRMRepository, CRMService
from architect.demand import DemandRepository
from architect.ledger import LedgerRepository, VerifiedProviderEvent
from architect.providers import CRMProvider, SandboxTransport
from architect.store import Store


class CRMTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "crm.db"
        self.store = Store(self.path)
        self.project = self.store.create_project("CRM test", "consent and attribution")
        self.store.set_trust(self.project["id"], "TRUSTED")
        self.store.configure_action_budget(self.project["id"], 100, 20, "USD")
        self.store.set_emergency_stop(False)
        self.gateway = ActionGateway(self.store)
        self.transport = SandboxTransport()
        provider = CRMProvider(transport=self.transport)
        self.gateway.register("send_transactional_email", provider)
        self.gateway.register("send_lifecycle_email", provider)
        self.gateway.register("pause_campaign", provider)
        self.crm = CRMService(
            self.path, self.gateway, self.store,
            webhook_secret="crm-test-secret", max_per_hour=20,
            max_per_contact_day=2,
        )
        self.demand = DemandRepository(self.path,self.store,self.gateway)
        self.contact = self.crm.repository.register_contact(
            self.project["id"], "provider-contact-1", "person@example.com",
            "granted", "signup_checkbox_2026-12-19",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def approval_for(self, payload, action="send_transactional_email"):
        approval = self.store.request_action_approval(
            self.project["id"], action, payload, "Owner-approved CRM send"
        )
        self.store.decide_approval(approval, "approved")
        return approval

    def transactional_payload(self, key, template="order-receipt"):
        return {
            "provider_contact_id":self.contact["provider_contact_id"],
            "template_id":template,"variables":{"order_reference":"order-1"},
            "unsubscribe_url":None,"idempotency_key":key,
            "approved_cost_amount":0,"approved_cost_currency":"USD",
        }

    def test_transactional_send_uses_gateway_and_never_stores_email_address(self):
        payload = self.transactional_payload("crm-send-1")
        approval = self.approval_for(payload)
        result = self.crm.send_message(
            self.project["id"],self.contact["id"],"transactional",
            "order-receipt",{"order_reference":"order-1"},approval,
            "crm-send-1",0,
        )
        self.assertEqual(result["status"],"sent")
        self.assertEqual(len(self.transport.calls),1)
        with self.crm.repository.db() as db:
            row=db.execute("SELECT * FROM crm_contacts WHERE id=?",(self.contact["id"],)).fetchone()
            self.assertNotIn("person@example.com",str(dict(row)))
        self.assertEqual(self.crm.repository.rate_limit_status(
            self.project["id"],self.contact["id"],20,2)["contact_day_count"],1)

    def test_one_click_unsubscribe_suppresses_all_future_sends(self):
        token=self.crm.repository.create_unsubscribe_token(self.contact["id"])
        result=self.crm.unsubscribe(token)
        self.assertEqual(result["status"],"unsubscribed")
        self.assertTrue(self.crm.repository.is_suppressed(
            self.project["id"],self.contact["email_hash"]))
        with self.assertRaisesRegex(PermissionError,"suppressed"):
            self.crm.send_message(
                self.project["id"],self.contact["id"],"transactional",
                "receipt",{},None,"send-after-unsubscribe",0,
            )

    def test_bounce_webhook_suppresses_contact_immediately(self):
        body=json.dumps({
            "id":"crm-event-1","project_id":self.project["id"],
            "provider_contact_id":"provider-contact-1","type":"bounce",
        },sort_keys=True).encode()
        signature="sha256="+hmac.new(
            b"crm-test-secret",body,hashlib.sha256
        ).hexdigest()
        result=self.crm.handle_webhook(body,signature)
        self.assertEqual(result["status"],"suppressed")
        self.assertTrue(self.crm.repository.is_suppressed(
            self.project["id"],self.contact["email_hash"]))
        with self.assertRaisesRegex(PermissionError,"suppressed"):
            self.crm.send_message(
                self.project["id"],self.contact["id"],"transactional",
                "receipt",{},None,"send-after-bounce",0,
            )

    def test_lifecycle_send_requires_consent_and_payload_bound_unsubscribe_token(self):
        token=self.crm.repository.create_unsubscribe_token(self.contact["id"])
        payload={
            "provider_contact_id":"provider-contact-1","template_id":"newsletter",
            "variables":{"topic":"product update"},
            "unsubscribe_url":"/api/unsubscribe/"+token,
            "idempotency_key":"lifecycle-1","approved_cost_amount":0,
            "approved_cost_currency":"USD",
        }
        approval=self.approval_for(payload,"send_lifecycle_email")
        result=self.crm.send_message(
            self.project["id"],self.contact["id"],"lifecycle","newsletter",
            {"topic":"product update"},approval,"lifecycle-1",0,token,
        )
        self.assertEqual(result["status"],"sent")
        self.assertEqual(result["unsubscribe_url"],"/api/unsubscribe/"+token)

    def test_rate_limit_blocks_excess_contact_messages(self):
        self.crm.max_per_contact_day=1
        payload=self.transactional_payload("rate-1")
        approval=self.approval_for(payload)
        self.crm.send_message(
            self.project["id"],self.contact["id"],"transactional",
            "order-receipt",{"order_reference":"order-1"},approval,"rate-1",0,
        )
        with self.assertRaisesRegex(PermissionError,"rate limit"):
            self.crm.send_message(
                self.project["id"],self.contact["id"],"transactional",
                "receipt",{"order_reference":"order-2"},None,"rate-2",0,
            )


    def test_one_time_email_verification_promotes_waitlist_to_verified_conversion(self):
        experiment=self.demand.create_experiment(
            self.project["id"],"waitlist","https://example.org/waitlist"
        )
        self.demand.record_event(experiment["id"],"view-verify","page_view","organic")
        self.demand.record_event(experiment["id"],"wait-verify","waitlist_submitted","organic")
        token=self.crm.repository.create_email_verification_token(
            self.contact["id"],experiment["id"]
        )
        result=self.crm.verify_email(token)
        self.assertEqual(result["status"],"email_verified")
        self.assertTrue(any(
            item["trigger"]=="Verified waitlist email conversion"
            for item in self.store.learning_records(project_id=self.project["id"],include_agency=False)
        ))
        self.assertEqual(self.demand.summary(experiment["id"])["verified_conversions"],1)
        replay=self.crm.repository.verify_email_token(token)
        self.assertEqual(replay["status"],"already_verified")
        self.assertEqual(self.demand.summary(experiment["id"])["verified_conversions"],1)

    def test_suppressed_contact_cannot_be_counted_as_verified_waitlist_demand(self):
        experiment=self.demand.create_experiment(
            self.project["id"],"waitlist","https://example.org/waitlist"
        )
        token=self.crm.repository.create_email_verification_token(
            self.contact["id"],experiment["id"]
        )
        unsubscribe=self.crm.repository.create_unsubscribe_token(self.contact["id"])
        self.crm.unsubscribe(unsubscribe)
        with self.assertRaisesRegex(PermissionError,"Suppressed contacts"):
            self.crm.repository.verify_email_token(token)


    def test_underperforming_campaign_pauses_only_when_trusted_policy_allows_it(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        repo=self.crm.repository
        repo.record_touchpoint(
            self.project["id"],self.contact["email_hash"],"search","cpc","campaign-low",
            "lead","e"*64,
        )
        commerce=CommerceService(self.path,store=self.store)
        order=commerce.create_order(
            project_id=self.project["id"],order_reference="order-low",
            amount_minor=1000,currency="USD",customer_ref="provider-contact-1",
            sku="sku-low",fulfillment_kind="digital",
        )
        ledger=LedgerRepository(self.path)
        payment=ledger.post_verified_event(VerifiedProviderEvent(
            event_id="payment-low",event_type="payment_succeeded",
            project_id=self.project["id"],order_id=order["id"],
            amount_minor=1000,currency="USD",source_hash="f"*64,
            verification_method="signed_webhook",
        ))
        repo.attribute_reconciled_revenue(
            self.project["id"],self.contact["email_hash"],order["id"],
            payment["transaction_id"],1000,"f"*64,
        )
        receipt=ledger.post_verified_event(VerifiedProviderEvent(
            event_id="receipt-low",event_type="provider_receipt",
            project_id=self.project["id"],order_id="receipt-low",
            amount_minor=2000,currency="USD",source_hash="1"*64,
            verification_method="signed_receipt",expense_category="ad_spend_meta",
        ))
        repo.record_ad_spend_from_ledger(
            self.project["id"],"campaign-low",receipt["transaction_id"]
        )
        action_settings=SimpleNamespace(
            policy_autonomy_enabled=True,policy_allowed_actions=("pause_campaign",),
            policy_max_single_action_usd=0,policy_daily_action_budget_usd=5,
            policy_approval_required_above_usd=0,
        )
        crm_settings=SimpleNamespace(policy_min_roas=1.5,policy_max_cac_usd=0)
        with patch("architect.actions.SETTINGS",action_settings),patch("architect.crm.SETTINGS",crm_settings):
            result=self.crm.pause_underperforming_channels(self.project["id"])
        self.assertEqual(result[0]["status"],"paused")
        self.assertEqual(self.transport.calls[-1]["result"]["status"],"sandbox_accepted")
        lessons=self.store.learning_records(project_id=self.project["id"],include_agency=False)
        self.assertTrue(any("ROAS" in item["trigger"] for item in lessons))

    def test_channel_attribution_uses_only_reconciled_ledger_revenue_and_ad_spend(self):
        repo=self.crm.repository
        repo.record_touchpoint(
            self.project["id"],self.contact["email_hash"],"search","cpc","campaign-a",
            "visit","a"*64,
        )
        repo.record_touchpoint(
            self.project["id"],self.contact["email_hash"],"search","cpc","campaign-a",
            "lead","b"*64,
        )
        commerce=CommerceService(self.path,store=self.store)
        order=commerce.create_order(
            project_id=self.project["id"],order_reference="order-a",
            amount_minor=5000,currency="USD",customer_ref="provider-contact-1",
            sku="sku-a",fulfillment_kind="digital",
        )
        ledger=LedgerRepository(self.path)
        payment=ledger.post_verified_event(VerifiedProviderEvent(
            event_id="payment-a",event_type="payment_succeeded",
            project_id=self.project["id"],order_id=order["id"],
            amount_minor=5000,currency="USD",source_hash="c"*64,
            verification_method="signed_webhook",
        ))
        repo.attribute_reconciled_revenue(
            self.project["id"],self.contact["email_hash"],order["id"],
            payment["transaction_id"],5000,"c"*64,
        )
        receipt=ledger.post_verified_event(VerifiedProviderEvent(
            event_id="receipt-ad-a",event_type="provider_receipt",
            project_id=self.project["id"],order_id="receipt-ad-a",
            amount_minor=2000,currency="USD",source_hash="d"*64,
            verification_method="signed_provider_receipt",
            expense_category="ad_spend_meta",
        ))
        repo.record_ad_spend_from_ledger(
            self.project["id"],"campaign-a",receipt["transaction_id"]
        )
        channel=repo.channel_performance(self.project["id"])[0]
        self.assertEqual(channel["verified_net_revenue_minor"],5000)
        self.assertEqual(channel["verified_ad_spend_minor"],2000)
        self.assertEqual(channel["roas"],2.5)
        self.assertEqual(channel["verified_leads"],1)

        repeat_order=commerce.create_order(
            project_id=self.project["id"],order_reference="order-b",
            amount_minor=3000,currency="USD",customer_ref="provider-contact-1",
            sku="sku-a",fulfillment_kind="digital",
        )
        repeat_payment=ledger.post_verified_event(VerifiedProviderEvent(
            event_id="payment-b",event_type="payment_succeeded",
            project_id=self.project["id"],order_id=repeat_order["id"],
            amount_minor=3000,currency="USD",source_hash="e"*64,
            verification_method="signed_webhook",
        ))
        repo.attribute_reconciled_revenue(
            self.project["id"],self.contact["email_hash"],repeat_order["id"],
            repeat_payment["transaction_id"],3000,"e"*64,
        )
        customers=repo.customer_performance_summary(self.project["id"])
        self.assertEqual(customers["identified_purchasing_customers"],1)
        self.assertEqual(customers["reconciled_paid_orders"],2)
        self.assertEqual(customers["repeat_purchasing_customers"],1)
        self.assertEqual(customers["repeat_customer_rate_pct"],100.0)
        self.assertEqual(customers["reconciled_customer_net_revenue"],80.0)
        campaigns=repo.campaign_performance_summary(self.project["id"])
        self.assertEqual(len(campaigns["campaigns"]),1)
        self.assertEqual(campaigns["campaigns"][0]["reconciled_net_revenue"],80.0)
        self.assertEqual(campaigns["campaigns"][0]["verified_ad_spend"],20.0)
        self.assertEqual(campaigns["campaigns"][0]["revenue_to_ad_spend_ratio"],4.0)


if __name__ == "__main__":
    unittest.main()
