import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from architect.store import Store
from architect.venture import VentureRepository


class DatasetPromotionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "venture.db"
        self.store = Store(self.path)
        self.project = self.store.create_project("Trusted data project", "verified dataset policy")
        self.store.set_trust(self.project["id"], "TRUSTED")
        self.repo = VentureRepository(self.path)
        self.opportunity = self.repo.create_opportunity(
            "Equipment pricing data", "Price transparency gap",
            "Independent operators", "United States",
        )
        self.evidence_id = "evidence-1"
        self.fetch_id = "fetch-1"
        with self.repo.db() as db:
            db.execute("INSERT INTO opportunity_evidence VALUES(?,?,?,?,?,?,?,?)", (
                self.evidence_id,self.opportunity["id"],"Public price dataset",
                "https://example.org/prices","2026-12-19T00:00:00+00:00",
                "Published unit prices by category","observation",0.5,
            ))
            db.execute(
                "INSERT INTO venture_businesses(id,opportunity_id,name,scale_type,stage,created_at,project_id) "
                "VALUES(?,?,?,?,?,?,?)",
                ("business-1",self.opportunity["id"],"Price Data Co","micro",
                 "building","2026-12-19T00:00:00+00:00",self.project["id"]),
            )
            self.insert_fetch(db,self.fetch_id,self.records())

    def tearDown(self):
        self.tmp.cleanup()

    def records(self):
        return [{"price":10+i,"count":1+i} for i in range(10)]

    def insert_fetch(self, db, fetch_id, records, status="reachable_dataset"):
        result={
            "content_sha256":"a"*64,"record_count":len(records),
            "field_names":["price","count"],"schema_sha256":"b"*64,
            "structured_records":records,
        }
        db.execute("INSERT INTO source_fetches VALUES(?,?,?,?,?,?)", (
            fetch_id,self.opportunity["id"],self.evidence_id,
            "2026-12-19T00:00:00+00:00",status,json.dumps(result),
        ))

    def settings(self):
        return SimpleNamespace(
            policy_autonomy_enabled=True,policy_dataset_auto_promote_enabled=True,
            policy_dataset_min_records=5,policy_dataset_max_missing_ratio=0.1,
            policy_dataset_max_outlier_ratio=0.05,
        )

    def promote(self, fetch_id=None):
        return self.repo.promote_dataset(
            self.project["id"],self.opportunity["id"],self.evidence_id,
            fetch_id or self.fetch_id,["price","count"],["price"],
        )

    def test_trusted_clean_dataset_is_auto_promoted_and_claim_linked(self):
        with patch("architect.config.SETTINGS",self.settings()):
            result=self.promote()
        self.assertEqual(result["status"],"promoted")
        self.assertEqual(result["evidence_class"],"verified_fact")
        with self.repo.db() as db:
            evidence=self.repo._evidence_with_fetch_status(db,self.opportunity["id"])
        self.assertEqual(evidence[0]["claim_verification_status"],"verified_fact")

    def test_policy_disabled_or_nontrusted_project_fails_closed(self):
        disabled=SimpleNamespace(**{**self.settings().__dict__,"policy_dataset_auto_promote_enabled":False})
        with patch("architect.config.SETTINGS",disabled):
            result=self.promote()
        self.assertEqual(result["reason"],"dataset_auto_promotion_policy_disabled")
        self.store.set_trust(self.project["id"],"PROVEN")
        with patch("architect.config.SETTINGS",self.settings()):
            result=self.promote()
        self.assertEqual(result["reason"],"trusted_project_required")

    def test_missing_values_and_outliers_are_rejected(self):
        bad=self.records()
        bad[0]["price"]=None
        bad[1]["price"]=10000
        with self.repo.db() as db:
            self.insert_fetch(db,"fetch-2",bad)
        with patch("architect.config.SETTINGS",self.settings()):
            result=self.promote("fetch-2")
        self.assertIn(result["reason"],("missing_value_ratio_exceeded","numeric_outlier_ratio_exceeded"))


    def test_configured_policy_auto_promotes_future_clean_dataset_without_manual_claim_review(self):
        self.repo.configure_dataset_promotion_policy(
            self.project["id"],self.opportunity["id"],self.evidence_id,
            ["price","count"],["price"],min_records=5,
            max_missing_ratio=0.1,max_outlier_ratio=0.05,enabled=True,
        )
        result_data={
            "status":"reachable_dataset","content_sha256":"c"*64,
            "schema_sha256":"d"*64,"field_names":["price","count"],
            "record_count":10,"structured_records":self.records(),
            "fetched_at":"2026-12-19T01:00:00+00:00",
        }
        with patch("architect.config.SETTINGS",self.settings()):
            fetch=self.repo.record_source_fetch_result(
                self.opportunity["id"],self.evidence_id,result_data
            )
        self.assertEqual(fetch["auto_promotion"]["status"],"promoted")
        self.assertEqual(fetch["auto_promotion"]["evidence_class"],"verified_fact")
        self.assertTrue(fetch["auto_promotion"]["verification_id"])

    def test_metadata_only_source_cannot_be_promoted(self):
        with self.repo.db() as db:
            self.insert_fetch(db,"fetch-2",self.records(),status="reachable_metadata_only")
        with patch("architect.config.SETTINGS",self.settings()):
            result=self.promote("fetch-2")
        self.assertEqual(result["reason"],"latest_source_is_not_a_structured_dataset")


if __name__ == "__main__":
    unittest.main()
