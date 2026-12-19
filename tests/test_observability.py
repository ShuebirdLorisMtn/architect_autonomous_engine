import tempfile
import unittest
from pathlib import Path

from architect.observability import ObservabilityRepository


class ObservabilityTests(unittest.TestCase):
    def test_records_route_latency_and_error_rates(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = ObservabilityRepository(Path(tmp) / "metrics.db")
            repo.record_request("/api/status", "GET", 200, 12.5)
            repo.record_request("/api/orders", "POST", 400, 25.0)
            result = repo.summary()
            self.assertEqual(result["summary"]["requests"], 2)
            self.assertEqual(result["summary"]["errors"], 1)
            self.assertEqual(result["summary"]["error_rate_pct"], 50.0)
            self.assertEqual(len(result["routes"]), 2)


if __name__ == "__main__":
    unittest.main()
