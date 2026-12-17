import unittest

from architect.domains import registrable_domain
from architect.venture import evaluate_build_readiness


class RegistrableDomainTests(unittest.TestCase):
    def test_collapses_common_subdomains_to_independent_publisher_domain(self):
        self.assertEqual(registrable_domain("https://www2.census.gov/data"), "census.gov")
        self.assertEqual(registrable_domain("https://api.usaspending.gov/api/v2"), "usaspending.gov")
        self.assertEqual(registrable_domain("https://news.publisher.example/story"), "publisher.example")

    def test_handles_common_multilabel_public_suffixes(self):
        self.assertEqual(registrable_domain("https://news.publisher.co.uk/story"), "publisher.co.uk")
        self.assertEqual(registrable_domain("https://portal.vendor.com.au"), "vendor.com.au")

    def test_preserves_loopback_hosts_for_local_model_detection(self):
        self.assertEqual(registrable_domain("http://localhost:11434"), "localhost")
        self.assertEqual(registrable_domain("http://127.0.0.1:11434"), "127.0.0.1")

    def test_readiness_does_not_count_subdomains_as_independent_sources(self):
        evidence = [
            {"id": "e1", "evidence_type": "observation",
             "source_url": "https://one.publisher.com/a", "latest_fetch_status": "reachable_metadata_only"},
            {"id": "e2", "evidence_type": "observation",
             "source_url": "https://two.publisher.com/b", "latest_fetch_status": "reachable_metadata_only"},
            {"id": "e3", "evidence_type": "public_data",
             "source_url": "https://www.publisher.com/c", "latest_fetch_status": "reachable_dataset"},
        ]
        result = evaluate_build_readiness({}, evidence)
        self.assertEqual(result["reachable_source_count"], 3)
        self.assertEqual(result["reachable_source_domain_count"], 1)
        self.assertTrue(any("three distinct reachable source domains" in item for item in result["blocking_reasons"]))

    def test_invalid_or_empty_hosts_do_not_create_fake_domains(self):
        self.assertEqual(registrable_domain(""), "")
        self.assertEqual(registrable_domain("not a URL"), "")


if __name__ == "__main__":
    unittest.main()
