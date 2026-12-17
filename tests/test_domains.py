import unittest

from architect.domains import registrable_domain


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

    def test_invalid_or_empty_hosts_do_not_create_fake_domains(self):
        self.assertEqual(registrable_domain(""), "")
        self.assertEqual(registrable_domain("not a URL"), "")


if __name__ == "__main__":
    unittest.main()
