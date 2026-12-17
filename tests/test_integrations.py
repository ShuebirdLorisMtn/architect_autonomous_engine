import io
import json
import zipfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from architect.integrations import CensusCBPStateData, GoogleNewsRSS, IntegrationRegistry, TrendsRSS, USASpendingAPI
from architect.orchestrator import AgencyManager
from architect.venture import VentureRepository


NEWS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><item>
<title>Regional manufacturer reports sustained order backlog</title>
<link>https://publisher.example/story</link>
<pubDate>Tue, 15 Dec 2026 12:00:00 GMT</pubDate>
<source url="https://publisher.example">Example Publisher</source>
</item></channel></rss>"""


class ResearchAdapterTests(unittest.TestCase):
    @patch("architect.integrations.urllib.request.urlopen")
    def test_news_feed_preserves_source_and_labels_signal_as_lead(self, mocked_open):
        mocked_open.side_effect = lambda *args, **kwargs: io.BytesIO(NEWS_XML)
        rows = GoogleNewsRSS().fetch(limit_per_query=1)
        self.assertEqual(len(rows), len(GoogleNewsRSS.QUERIES))
        self.assertTrue(any("acquisition" in query for query in GoogleNewsRSS.QUERIES))
        first = rows[0]
        self.assertEqual(first["source"], "https://publisher.example/story")
        self.assertEqual(first["source_name"], "Example Publisher")
        self.assertEqual(first["signal_type"], "industry_news")
        self.assertIn("not verified demand", first["interpretation_limit"])

    @patch("architect.integrations.urllib.request.urlopen")
    def test_usaspending_search_returns_primary_contract_records_and_request_provenance(self, mocked_open):
        payload = {
            "results": [{
                "Award ID": "CONT-123",
                "Recipient Name": "Regional Equipment Services",
                "Award Amount": 1250000.0,
                "Awarding Agency": "Department of Example",
                "Description": "Industrial equipment maintenance services",
                "NAICS": "811310",
                "Place of Performance State Code": 1,
                "Start Date": "2025-01-01",
                "End Date": "2026-12-31",
                "Award Type": "DELIVERY ORDER",
                "generated_internal_id": "CONT_AWD_123",
                "Recipient UEI": "UEI123",
            }],
            "page_metadata": {"page": 1, "hasNext": False},
            "messages": [],
        }
        mocked_open.return_value = io.BytesIO(json.dumps(payload).encode("utf-8"))
        adapter = USASpendingAPI()
        rows = adapter.search_awards("industrial equipment maintenance", limit=1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["recipient_name"], "Regional Equipment Services")
        self.assertEqual(rows[0]["award_amount"], 1250000.0)
        self.assertEqual(adapter.last_response["result_count"], 1)
        request = mocked_open.call_args.args[0]
        self.assertEqual(request.full_url, adapter.endpoint)
        self.assertEqual(request.get_method(), "POST")
        request_payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request_payload["filters"]["award_type_codes"], ["A", "B", "C", "D"])
        self.assertEqual(request_payload["filters"]["keywords"], ["industrial equipment maintenance"])
        self.assertIn("Award Amount", request_payload["fields"])
        self.assertEqual(request_payload["spending_level"], "awards")

    def test_census_cbp_state_data_filters_naics_and_all_legal_forms(self):
        content = (
            "01,811310,-,G,100,H,5000,J,20000,12\n"
            "12,811310,-,G,200,G,10000,H,40000,20\n"
            "12,811310,C,G,10,G,500,G,1000,1\n"
            "01,541330,-,G,20,G,1000,G,5000,5\n"
        )
        archive_bytes = io.BytesIO()
        with zipfile.ZipFile(archive_bytes, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("cbp23st.txt", content)
        adapter = CensusCBPStateData(downloader=lambda url: archive_bytes.getvalue())
        rows = adapter.search_by_naics(["811310"])
        self.assertEqual([row["state"] for row in rows], ["Florida", "Alabama"])
        self.assertEqual(rows[0]["establishments"], 20)
        self.assertEqual(rows[0]["employees"], 200)
        self.assertEqual(rows[0]["annual_payroll_thousands"], 40000)
        self.assertEqual(rows[1]["noise_flags"]["annual_payroll"], "J")
        self.assertEqual(adapter.last_response["dataset_year"], 2023)
        self.assertEqual(adapter.last_response["naics_vintage"], "2017")
        self.assertIn("nonemployer businesses are excluded", adapter.last_response["scope_limitations"][0])

    def test_census_cbp_state_data_never_fabricates_on_download_failure(self):
        adapter = CensusCBPStateData(
            downloader=lambda url: (_ for _ in ()).throw(OSError("Census download unavailable"))
        )
        self.assertEqual(adapter.search_by_naics(["811310"]), [])
        self.assertIsNone(adapter.last_response)
        self.assertIn("Census download unavailable", adapter.failures[0]["error"])

    def test_registry_reports_procurement_and_public_source_capabilities(self):
        statuses = IntegrationRegistry().statuses()
        by_name = {item.name: item for item in statuses}
        self.assertEqual(by_name["USAspending.gov API"].status, "available")
        self.assertEqual(by_name["Public source reachability"].status, "available")
        self.assertEqual(by_name["Census County Business Patterns 2023"].status, "available")
        self.assertIn("not open solicitations", by_name["USAspending.gov API"].description)
        self.assertIn("nonemployers excluded", by_name["Census County Business Patterns 2023"].description)
        self.assertIn("pending concordance review", by_name["Census County Business Patterns 2023"].description)

    @patch("architect.integrations.urllib.request.urlopen")
    def test_usaspending_failure_is_recorded_without_fabricating_awards(self, mocked_open):
        mocked_open.side_effect = OSError("provider unavailable")
        adapter = USASpendingAPI()
        self.assertEqual(adapter.search_awards("industrial maintenance"), [])
        self.assertIsNone(adapter.last_response)
        self.assertEqual(len(adapter.failures), 1)
        self.assertIn("provider unavailable", adapter.failures[0]["error"])

    @patch("architect.integrations.urllib.request.urlopen")
    def test_topic_search_includes_government_and_academic_source_leads(self, mocked_open):
        mocked_open.side_effect = lambda *args, **kwargs: io.BytesIO(NEWS_XML)
        adapter = GoogleNewsRSS()
        rows = adapter.fetch_primary_topic("industrial maintenance backlog", limit=1)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["signal_type"] == "public_source_candidate" for row in rows))
        self.assertTrue(any("site:.gov" in row["query"] for row in rows))
        self.assertTrue(any("site:.edu" in row["query"] for row in rows))
        self.assertIn("does not by itself prove", rows[0]["interpretation_limit"])

    @patch("architect.integrations.urllib.request.urlopen")
    def test_news_query_failure_does_not_abort_remaining_discovery(self, mocked_open):
        calls = {"count": 0}
        lock = threading.Lock()
        def response(*args, **kwargs):
            with lock:
                calls["count"] += 1
                current = calls["count"]
            if current == 1:
                raise TimeoutError("one query timed out")
            return io.BytesIO(NEWS_XML)
        mocked_open.side_effect = response
        adapter = GoogleNewsRSS()
        rows = adapter.fetch(limit_per_query=1)
        self.assertEqual(calls["count"], len(adapter.QUERIES))
        self.assertEqual(len(rows), len(adapter.QUERIES) - 1)
        self.assertEqual(len(adapter.failures), 1)
        self.assertIn("timed out", adapter.failures[0]["error"])

    def test_trends_geo_validation_rejects_arbitrary_url_input(self):
        with self.assertRaises(ValueError):
            TrendsRSS().fetch("https://attacker.example")

    @patch.object(GoogleNewsRSS, "fetch", return_value=[{
        "topic": "Order backlog", "source": "https://publisher.example/story",
        "source_name": "Example Publisher", "signal_type": "industry_news",
    }])
    @patch.object(TrendsRSS, "fetch", side_effect=RuntimeError("feed timeout"))
    def test_registry_returns_partial_results_and_source_failures(self, trends, news):
        result = IntegrationRegistry().market_signals("US")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["retrieved_count"], 1)
        self.assertEqual(result["source_failures"][0]["source"], "Google Trends RSS")
        self.assertIn("not establish customer demand", result["warning"])

    @patch.object(GoogleNewsRSS, "fetch", side_effect=RuntimeError("news unavailable"))
    @patch.object(TrendsRSS, "fetch", side_effect=RuntimeError("trends unavailable"))
    def test_registry_reports_unavailable_when_all_sources_fail(self, trends, news):
        result = IntegrationRegistry().market_signals("US")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["retrieved_count"], 0)
        self.assertEqual(len(result["source_failures"]), 2)

    @patch("architect.integrations.IntegrationRegistry.market_signals")
    def test_manager_persists_scan_history_without_creating_opportunities(self, scan):
        scan.return_value = {
            "status": "success",
            "retrieved_count": 1,
            "items": [{
                "topic": "Regional maintenance backlog",
                "source": "https://publisher.example/story",
                "source_name": "Example Publisher",
                "signal_type": "industry_news",
            }],
            "warning": "Research leads only",
        }
        with tempfile.TemporaryDirectory() as tmp:
            manager = object.__new__(AgencyManager)
            manager.venture = VentureRepository(Path(tmp) / "venture.db")
            result = manager.scan_market_discovery("US")
            self.assertEqual(result["stored_count"], 1)
            self.assertEqual(len(manager.venture.discovery_runs()), 1)
            self.assertEqual(len(manager.venture.market_signals()), 1)
            self.assertEqual(manager.venture.opportunities(), [])


if __name__ == "__main__":
    unittest.main()
