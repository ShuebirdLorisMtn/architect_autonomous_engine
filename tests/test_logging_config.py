import json
import logging
import unittest

from architect.logging_config import JSONLogFormatter


class StructuredLoggingTests(unittest.TestCase):
    def test_json_logs_are_structured_and_redact_credentials(self):
        record=logging.LogRecord(
            "architect.test",logging.WARNING,"test.py",10,
            "Provider failed api_key=super-secret token=private-token",
            (),None,
        )
        rendered=JSONLogFormatter().format(record)
        parsed=json.loads(rendered)
        self.assertEqual(parsed["level"],"WARNING")
        self.assertEqual(parsed["logger"],"architect.test")
        self.assertNotIn("super-secret",rendered)
        self.assertNotIn("private-token",rendered)
        self.assertIn("[REDACTED]",parsed["message"])


if __name__=="__main__":
    unittest.main()
