import hashlib
import unittest

from architect.source_verification import MAX_BODY_BYTES, SourceVerifier


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b""):
        self.status = status
        self.headers = headers or {"Content-Type": "text/html; charset=utf-8"}
        self.body = body

    def getheaders(self):
        return list(self.headers.items())

    def read(self, size=-1):
        return self.body[:size] if size >= 0 else self.body


class FakeConnection:
    def __init__(self, response):
        self.response = response
        self.request_args = None
        self.closed = False

    def request(self, method, path, headers=None):
        self.request_args = (method, path, headers or {})

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class SourceVerificationTests(unittest.TestCase):

    def test_authenticated_provider_verification_is_pinned_read_only_and_redacted(self):
        connection=FakeConnection(FakeResponse(
            headers={"Content-Type":"application/json"},body=b'{"ok":true}',
        ))
        verifier=SourceVerifier(
            connection_factory=lambda host,ip,timeout:connection,
            resolver=lambda host:"93.184.216.34",
        )
        result=verifier.verify_authenticated_endpoint(
            "https://provider.example/health","sensitive-provider-token"
        )
        self.assertEqual(result["status"],"verified")
        self.assertFalse(result["side_effects"])
        self.assertEqual(connection.request_args[0],"GET")
        self.assertEqual(connection.request_args[2]["Authorization"],
                         "Bearer sensitive-provider-token")
        self.assertNotIn("sensitive-provider-token",str(result))
        self.assertTrue(connection.closed)

    def test_authenticated_provider_verification_reports_invalid_credentials(self):
        connection=FakeConnection(FakeResponse(status=401,body=b"unauthorized"))
        verifier=SourceVerifier(
            connection_factory=lambda host,ip,timeout:connection,
            resolver=lambda host:"93.184.216.34",
        )
        result=verifier.verify_authenticated_endpoint(
            "https://provider.example/health","invalid-token"
        )
        self.assertEqual(result["status"],"invalid_credentials")

    def test_reachable_html_records_metadata_hash_and_limited_excerpt(self):
        body = (
            b"<html><head><title>Example Source</title>"
            b"<meta name='description' content='A public industry report'></head>"
            b"<body><nav>Navigation text</nav><p>Observed public information.</p>"
            b"<script>ignore this secret</script></body></html>"
        )
        connection = FakeConnection(FakeResponse(body=body))
        verifier = SourceVerifier(
            connection_factory=lambda host, ip, timeout: connection,
            resolver=lambda host: "93.184.216.34",
        )
        result = verifier.verify_url("https://source.example/report?q=1")
        self.assertEqual(result["status"], "reachable_metadata_only")
        self.assertEqual(result["page_title"], "Example Source")
        self.assertEqual(result["page_description"], "A public industry report")
        self.assertIn("Observed public information", result["excerpt"])
        self.assertNotIn("Navigation text", result["excerpt"])
        self.assertNotIn("ignore this secret", result["excerpt"])
        self.assertEqual(result["content_sha256"], hashlib.sha256(body).hexdigest())
        self.assertEqual(connection.request_args[0], "GET")
        self.assertEqual(connection.request_args[1], "/report?q=1")
        self.assertTrue(connection.closed)

    def test_json_array_is_extracted_as_structured_dataset_with_hash_and_provenance(self):
        body = b'[{"region":"AL","customers":12},{"region":"GA","customers":18}]'
        connection = FakeConnection(FakeResponse(
            headers={"Content-Type": "application/json; charset=utf-8"},
            body=body,
        ))
        verifier = SourceVerifier(
            connection_factory=lambda host, ip, timeout: connection,
            resolver=lambda host: "93.184.216.34",
        )
        result = verifier.verify_url("https://data.example/customers.json")
        self.assertEqual(result["status"], "reachable_dataset")
        self.assertEqual(result["dataset_format"], "json")
        self.assertEqual(result["record_count"], 2)
        self.assertEqual(result["field_names"], ["customers", "region"])
        self.assertEqual(result["content_sha256"], hashlib.sha256(body).hexdigest())
        self.assertIn('"region": "AL"', result["excerpt"])

    def test_csv_and_tsv_are_extracted_as_structured_datasets(self):
        for content_type, body, expected_format in (
            ("text/csv", b"region,customers\nAL,12\nGA,18\n", "csv"),
            ("text/tab-separated-values", b"region\tcustomers\nAL\t12\n", "tsv"),
        ):
            with self.subTest(content_type=content_type):
                connection = FakeConnection(FakeResponse(
                    headers={"Content-Type": content_type},
                    body=body,
                ))
                verifier = SourceVerifier(
                    connection_factory=lambda host, ip, timeout: connection,
                    resolver=lambda host: "93.184.216.34",
                )
                result = verifier.verify_url("https://data.example/records")
                self.assertEqual(result["status"], "reachable_dataset")
                self.assertEqual(result["dataset_format"], expected_format)
                self.assertGreater(result["record_count"], 0)
                self.assertIn("customers", result["field_names"])

    def test_json_without_a_record_collection_is_not_a_dataset(self):
        connection = FakeConnection(FakeResponse(
            headers={"Content-Type": "application/json"},
            body=b'{"message":"ok"}',
        ))
        verifier = SourceVerifier(
            connection_factory=lambda host, ip, timeout: connection,
            resolver=lambda host: "93.184.216.34",
        )
        result = verifier.verify_url("https://data.example/status.json")
        self.assertEqual(result["status"], "reachable_unsupported_content_type")
        self.assertEqual(result["record_count"] if "record_count" in result else None, None)

    def test_non_https_and_private_addresses_are_rejected_before_connect(self):
        calls = []
        verifier = SourceVerifier(
            connection_factory=lambda *args, **kwargs: calls.append(args),
            resolver=lambda host: "93.184.216.34",
        )
        http = verifier.verify_url("http://source.example/report")
        private = verifier.verify_url("https://127.0.0.1/admin")
        self.assertEqual(http["status"], "unreachable_or_rejected")
        self.assertEqual(private["status"], "unreachable_or_rejected")
        self.assertEqual(calls, [])

    def test_hostname_resolving_to_private_ip_is_rejected(self):
        calls = []
        verifier = SourceVerifier(
            connection_factory=lambda *args, **kwargs: calls.append(args),
            resolver=lambda host: "10.0.0.8",
        )
        result = verifier.verify_url("https://source.example/report")
        self.assertEqual(result["status"], "unreachable_or_rejected")
        self.assertIn("non-public IP", result["error"])
        self.assertEqual(calls, [])

    def test_redirect_to_private_address_is_rejected(self):
        first = FakeConnection(FakeResponse(
            status=302,
            headers={"Location": "https://127.0.0.1/private", "Content-Length": "0"},
        ))
        calls = []
        verifier = SourceVerifier(
            connection_factory=lambda *args, **kwargs: calls.append(args) or first,
            resolver=lambda host: "93.184.216.34",
        )
        result = verifier.verify_url("https://source.example/redirect")
        self.assertEqual(result["status"], "unreachable_or_rejected")
        self.assertEqual(len(calls), 1)
        self.assertIn("Non-public IP", result["error"])

    def test_empty_html_is_not_misclassified_as_extractable_metadata(self):
        connection = FakeConnection(FakeResponse(body=b"<html><body></body></html>"))
        verifier = SourceVerifier(
            connection_factory=lambda *args, **kwargs: connection,
            resolver=lambda host: "93.184.216.34",
        )
        result = verifier.verify_url("https://source.example/empty")
        self.assertEqual(result["status"], "reachable_no_extractable_metadata")
        self.assertIn("no readable", result["error"])

    def test_unsupported_content_type_is_reachable_but_not_extracted(self):
        connection = FakeConnection(FakeResponse(
            headers={"Content-Type": "application/pdf"},
            body=b"%PDF-1.7",
        ))
        verifier = SourceVerifier(
            connection_factory=lambda *args, **kwargs: connection,
            resolver=lambda host: "93.184.216.34",
        )
        result = verifier.verify_url("https://source.example/report.pdf")
        self.assertEqual(result["status"], "reachable_unsupported_content_type")
        self.assertEqual(result["content_type"], "application/pdf")
        self.assertEqual(result["page_title"], "")

    def test_oversized_source_response_is_rejected(self):
        connection = FakeConnection(FakeResponse(
            headers={"Content-Type": "text/html", "Content-Length": str(MAX_BODY_BYTES + 1)},
            body=b"x",
        ))
        verifier = SourceVerifier(
            connection_factory=lambda *args, **kwargs: connection,
            resolver=lambda host: "93.184.216.34",
        )
        result = verifier.verify_url("https://source.example/large")
        self.assertEqual(result["status"], "unreachable_or_rejected")
        self.assertIn("response size", result["error"])


    def test_metadata_service_and_ipv6_private_addresses_are_rejected(self):
        calls = []
        verifier = SourceVerifier(
            connection_factory=lambda *args, **kwargs: calls.append(args),
            resolver=lambda host: "93.184.216.34",
        )
        for url in (
            "https://169.254.169.254/latest/meta-data/",
            "https://[fd00::1]/internal",
            "https://[::1]/",
            "https://192.168.1.1/",
            "https://172.16.0.1/",
        ):
            with self.subTest(url=url):
                result = verifier.verify_url(url)
                self.assertEqual(result["status"], "unreachable_or_rejected")
        self.assertEqual(calls, [])

    def test_credentials_and_nonstandard_https_ports_are_rejected(self):
        calls = []
        verifier = SourceVerifier(
            connection_factory=lambda *args, **kwargs: calls.append(args),
            resolver=lambda host: "93.184.216.34",
        )
        for url in (
            "https://user:password@source.example/private",
            "https://source.example:8443/private",
        ):
            with self.subTest(url=url):
                result = verifier.verify_url(url)
                self.assertEqual(result["status"], "unreachable_or_rejected")
        self.assertEqual(calls, [])

    def test_redirect_to_non_https_is_rejected_before_second_connection(self):
        first = FakeConnection(FakeResponse(
            status=302,
            headers={"Location": "http://source.example/insecure", "Content-Length": "0"},
        ))
        calls = []
        verifier = SourceVerifier(
            connection_factory=lambda *args, **kwargs: calls.append(args) or first,
            resolver=lambda host: "93.184.216.34",
        )
        result = verifier.verify_url("https://source.example/redirect")
        self.assertEqual(result["status"], "unreachable_or_rejected")
        self.assertEqual(len(calls), 1)
        self.assertIn("HTTPS", result["error"])

    def test_dns_resolver_rejects_hostname_with_mixed_public_and_private_answers(self):
        import socket
        original = socket.getaddrinfo
        def mixed_answers(host, port, type=None):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.9", 443)),
            ]
        socket.getaddrinfo = mixed_answers
        try:
            with self.assertRaisesRegex(ValueError, "non-public"):
                SourceVerifier._resolve_public_ip("mixed.example")
        finally:
            socket.getaddrinfo = original


if __name__ == "__main__":
    unittest.main()
