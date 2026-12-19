import hashlib
import hmac
import json
import tempfile
import time
import unittest
from pathlib import Path

from architect.commerce import CommerceService
from architect.store import Store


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
        lessons=self.store.learning_records(project_id=self.project["id"],include_agency=False)
        self.assertTrue(any(item["evidence_class"]=="verified_fact" and
                            item["evidence_ref"]==result["ledger"]["transaction_id"]
                            for item in lessons))

    def test_forged_signature_and_stale_timestamp_are_rejected(self):
        body = self.stripe_event("evt-forged", "order.authorized", {
            "metadata":{"project_id":self.project["id"],"order_id":self.order["id"]},
        })
        with self.assertRaisesRegex(ValueError, "Invalid Stripe"):
            self.send_stripe(body, "t=" + str(int(time.time())) + ",v1=bad")
        stale = int(time.time()) - 1000
        with self.assertRaisesRegex(ValueError, "replay window"):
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


if __name__ == "__main__":
    unittest.main()
