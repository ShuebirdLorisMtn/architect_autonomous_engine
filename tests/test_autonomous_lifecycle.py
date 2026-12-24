import hashlib
import hmac
import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from architect.actions import ActionGateway
from architect.commerce import CommerceService
from architect.crm import CRMService
from architect.demand import DemandRepository
from architect.deployment import DeploymentService
from architect.exit_readiness import ExitReadinessRepository
from architect.finance import FinanceService
from architect.ledger import LedgerRepository
from architect.providers import DigitalFulfillmentProvider, DeploymentProvider, StripeProvider
from architect.sourcing import SourcingRepository
from architect.store import Store
from architect.venture import VentureRepository
from architect.config import SETTINGS


class StaticTransport:
    def __init__(self,result):
        self.result=result
        self.calls=[]
    def request(self,method,url,token,payload,content_type="application/json"):
        self.calls.append({"method":method,"url":url,"payload":payload,"content_type":content_type})
        return dict(self.result)


class FakeSourceVerifier:
    def verify_url(self,url):
        return {"status":"reachable_dataset","http_status":200,"domain":"supplier.example",
                "content_sha256":"a"*64,"field_names":["price"],
                "record_count":10,"excerpt":"verified test source"}


def stripe_signature(body,secret):
    timestamp=int(time.time())
    signed=str(timestamp).encode()+b"."+body
    digest=hmac.new(secret.encode(),signed,hashlib.sha256).hexdigest()
    return "t="+str(timestamp)+",v1="+digest


def hmac_signature(body,secret):
    return "sha256="+hmac.new(secret.encode(),body,hashlib.sha256).hexdigest()


class AutonomousLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"autonomous.db"
        self.store=Store(self.path)
        self.project=self.store.create_project("Lifecycle venture","sandbox end-to-end proof")
        self.project_id=self.project["id"]
        self.store.set_trust(self.project_id,"TRUSTED")
        self.store.configure_action_budget(self.project_id,100,50,"USD")
        self.store.set_emergency_stop(False)
        self.gateway=ActionGateway(self.store)
        self.deploy_transport=StaticTransport({"status":"sandbox_accepted","deployment_id":"dep-1"})
        self.stripe_transport=StaticTransport({
            "id":"cs_test_lifecycle","url":"https://checkout.stripe.com/c/pay/cs_test_lifecycle"
        })
        self.gateway.register("deploy_staging",DeploymentProvider(transport=self.deploy_transport))
        self.gateway.register("create_checkout_session",StripeProvider(transport=self.stripe_transport))
        self.policy=replace(
            SETTINGS,policy_autonomy_enabled=True,
            policy_allowed_actions=("deploy_staging","create_checkout_session","fulfill_digital"),
            policy_max_single_action_usd=0,policy_daily_action_budget_usd=20,
            policy_approval_required_above_usd=0,
            policy_min_roas=1.5,policy_max_cac_usd=0,
        )
        self.venture=VentureRepository(self.path)
        self.signals=self.venture.record_market_signals([{
            "topic":"Industrial operators report repeated manual reporting burden",
            "source":"sandbox_industry_signal","signal_type":"industry_news",
            "approx_traffic":None,"source_url":"https://signals.example/industry",
        }],geography="US")
        self.assertEqual(len(self.signals),1)
        self.opportunity=self.venture.create_opportunity(
            "Verified industrial templates","Repeated manual reporting pain",
            "Small industrial operators","United States",
        )
        with self.venture.db() as db:
            db.execute("INSERT INTO venture_businesses(id,opportunity_id,name,scale_type,stage,created_at,project_id) "
                       "VALUES(?,?,?,?,?,?,?)",(
                "business-lifecycle",self.opportunity["id"],"Industrial Template Co",
                "micro","building","2026-12-19T00:00:00+00:00",self.project_id,
            ))
        self.demand=DemandRepository(self.path,self.store,self.gateway)
        self.crm=CRMService(
            self.path,self.gateway,self.store,webhook_secret="crm-secret",
            max_per_hour=20,max_per_contact_day=2,
        )
        self.experiment=self.demand.create_experiment(
            self.project_id,"waitlist","https://venture.example/waitlist"
        )
        self.contact=self.crm.repository.register_contact(
            self.project_id,"provider-contact-lifecycle","buyer@example.org",
            "granted","waitlist_consent_checkbox",
        )
        self.crm.repository.record_touchpoint(
            self.project_id,self.contact["email_hash"],"search","cpc","launch-campaign",
            "visit","1"*64,
        )
        self.crm.repository.record_touchpoint(
            self.project_id,self.contact["email_hash"],"search","cpc","launch-campaign",
            "lead","2"*64,
        )
        self.demand.record_event(self.experiment["id"],"view-1","page_view","search")
        self.demand.record_event(self.experiment["id"],"wait-1","waitlist_submitted","search")
        verify_token=self.crm.repository.create_email_verification_token(
            self.contact["id"],self.experiment["id"]
        )
        self.assertEqual(self.crm.verify_email(verify_token)["status"],"email_verified")
        self.sourcing=SourcingRepository(
            self.path,source_verifier=FakeSourceVerifier(),action_gateway=self.gateway
        )
        self.quote=self.sourcing.ingest_quote(
            project_id=self.project_id,supplier_name="Verified Supplier",
            supplier_domain="supplier.example",source_url="https://supplier.example/quote",
            quote_reference="Q-2026-1",unit_cost="20.00",currency="USD",
            moq=1,lead_time_days=3,sla="Digital delivery SLA",
            quote_document="Supplier quote document verified in sandbox. "*5,
        )
        self.sourcing.verify_quote(self.quote["id"],"Owner reviewed quote and supplier identity")
        self.ledger=LedgerRepository(self.path)
        self.digital_root=Path(self.tmp.name)/"digital-assets"
        self.digital_root.mkdir()
        (self.digital_root/"template-pack.pdf").write_bytes(b"verified digital asset payload")
        self.commerce=CommerceService(
            self.path,action_gateway=self.gateway,ledger=self.ledger,
            stripe_secret="stripe-secret",fulfillment_secret="fulfillment-secret",
            store=self.store,crm=self.crm,demand=self.demand,
            digital_asset_root=self.digital_root,
            digital_license_secret="digital-license-secret-32-characters",
        )
        self.commerce.register_digital_asset(
            self.project_id,"template-pack","template-pack.pdf",max_downloads=1
        )
        self.gateway.register("fulfill_digital",DigitalFulfillmentProvider(
            self.commerce.repository,"digital-license-secret-32-characters"
        ))
        self.deployment=DeploymentService(
            self.path,self.gateway,source_verifier=FakeSourceVerifier(),
            tls_checker=lambda url:(True,"2027-12-31T00:00:00+00:00"),
        )
        self.exit=ExitReadinessRepository(self.path)
        self.finance=FinanceService(self.path,self.store)

    def tearDown(self):
        self.tmp.cleanup()

    def test_signal_to_verified_financials_deploy_checkout_fulfillment_learning_and_data_room(self):
        with patch("architect.actions.SETTINGS",self.policy):
            deployed=self.deployment.deploy(
                self.project_id,None,{
                    "provider":"sandbox-hosting","environment":"staging",
                    "release_id":"release-001","target_url":"https://venture.example",
                    "rollback_target":"release-000","idempotency_key":"deploy-lifecycle-1",
                    "approved_cost_amount":0,"approved_cost_currency":"USD",
                },
            )
        health=self.deployment.check_health(deployed["deployment"]["id"])
        self.assertEqual(health["overall_status"],"healthy")

        with patch("architect.actions.SETTINGS",self.policy):
            checkout=self.commerce.create_checkout_session(
                self.project_id,None,order_reference="lifecycle-order-1",
                amount_minor=10000,currency="USD",
                customer_ref="provider-contact-lifecycle",sku="template-pack",
                product_name="Industrial template pack",
                success_url="https://venture.example/success?session={CHECKOUT_SESSION_ID}",
                cancel_url="https://venture.example/cancel",
                idempotency_key="checkout-lifecycle-1",experiment_id=self.experiment["id"],
            )
        order_id=checkout["order"]["id"]
        payment_body=json.dumps({
            "id":"evt-lifecycle-payment","type":"checkout.session.completed",
            "data":{"object":{
                "metadata":{"project_id":self.project_id,"order_id":order_id,
                            "experiment_id":self.experiment["id"]},
                "amount_total":10000,"currency":"usd","payment_status":"paid",
            }},
        },sort_keys=True).encode()
        payment=self.commerce.handle_stripe_webhook(
            payment_body,stripe_signature(payment_body,"stripe-secret")
        )
        self.assertEqual(payment["order"]["state"],"paid")
        self.assertEqual(payment["demand_conversion"]["status"],"verified_conversion_recorded")

        with patch("architect.actions.SETTINGS",self.policy):
            fulfillment=self.commerce.dispatch_fulfillment(
                self.project_id,None,order_id,"fulfill-lifecycle-1"
            )
        self.assertEqual(fulfillment["status"],"digital_license_issued")
        self.assertEqual(fulfillment["order"]["state"],"fulfilled")
        download_token=fulfillment["download_url"].rsplit("/",1)[-1]
        downloaded,download_name=self.commerce.download_digital_asset(download_token)
        self.assertEqual(downloaded,b"verified digital asset payload")
        self.assertEqual(download_name,"template-pack.pdf")
        with self.assertRaises(PermissionError):
            self.commerce.download_digital_asset(download_token)
        self.assertEqual(
            [item["to_state"] for item in self.commerce.repository.order_transitions(order_id)],
            ["created","authorized","paid","fulfilling","fulfilled"],
        )

        fixed_receipt_body=json.dumps({
            "id":"evt-lifecycle-hosting","project_id":self.project_id,
            "data":{"object":{"amount_minor":1000,"currency":"usd","expense_category":"hosting"}},
        },sort_keys=True).encode()
        fixed_receipt=self.commerce.handle_provider_receipt_webhook(
            fixed_receipt_body,hmac_signature(fixed_receipt_body,"fulfillment-secret")
        )
        ad_receipt_body=json.dumps({
            "id":"evt-lifecycle-ad","project_id":self.project_id,
            "data":{"object":{
                "amount_minor":2000,"currency":"usd",
                "expense_category":"ad_spend_meta","campaign":"launch-campaign",
            }},
        },sort_keys=True).encode()
        ad_receipt=self.commerce.handle_provider_receipt_webhook(
            ad_receipt_body,hmac_signature(ad_receipt_body,"fulfillment-secret")
        )
        self.crm.pause_underperforming_channels(self.project_id)
        snapshot=self.crm.repository.snapshot_channel_performance(self.project_id)[0]
        self.assertEqual(snapshot["roas"],5.0)
        self.assertEqual(self.demand.summary(self.experiment["id"])["verified_conversions"],2)

        economics=self.finance.calculate_for_project(
            self.project_id,selling_price=100,variable_cost=20,monthly_fixed_cost=10,
            customer_acquisition_cost=20,
            evidence_refs={
                "selling_price":payment["ledger"]["transaction_id"],
                "variable_cost":self.quote["id"],
                "monthly_fixed_cost":[fixed_receipt["ledger"]["transaction_id"]],
                "customer_acquisition_cost":snapshot["snapshot_id"],
            },
        )
        self.assertEqual(economics["gross_margin_pct"],"80.00")
        self.assertEqual(economics["break_even_units_per_month"],1)

        action_ids=[]
        with self.store.db() as db:
            action_ids=[row["id"] for row in db.execute(
                "SELECT id FROM action_audit WHERE project_id=? AND outcome='completed' ORDER BY created_at",
                (self.project_id,),
            ).fetchall()]
        draft=self.exit.generate_sop_from_action_history(
            "business-lifecycle","fulfillment","Order-to-fulfillment SOP",action_ids
        )
        self.exit.verify_sop(draft["id"],"Reviewed sandbox execution history and transition evidence")
        asset=self.exit.add_asset(
            "business-lifecycle","domain","venture.example","domain registration record",
            evidence_ref=fixed_receipt["ledger"]["transaction_id"],
            ownership_status="business_owned",
        )
        self.exit.verify_asset(asset["id"],"Verified registration and receipt evidence")
        room=self.exit.build_data_room("business-lifecycle")
        self.assertTrue(room["id"])
        self.assertEqual(len(room["ledger_hash"]),64)
        self.assertTrue(room["manifest"]["exit_readiness"]["id"])
        lessons=self.store.learning_records(project_id=self.project_id,include_agency=False)
        self.assertTrue(any(item["evidence_class"]=="verified_fact" for item in lessons))
        self.assertEqual(self.ledger.summary(self.project_id)["gross_revenue"],100.0)
        self.assertEqual(self.ledger.summary(self.project_id)["verified_expenses_and_fees"],30.0)


if __name__=="__main__":
    unittest.main()
