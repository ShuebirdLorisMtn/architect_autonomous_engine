import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which("node"), "Node.js is unavailable; dashboard syntax check skipped")
class DashboardJavaScriptTests(unittest.TestCase):
    def test_owner_token_feedback_and_business_lifecycle_tab_targets_exist(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "dashboard.html").read_text(encoding="utf-8")
        self.assertIn('id="tokenNotice"', html)
        self.assertIn('$("tokenNotice")', html)
        self.assertIn('data-tab="businesses"', html)
        self.assertIn('id="tab-businesses"', html)
        self.assertIn("verifyEvidenceSource", html)
        self.assertIn("showEvidenceFetchHistory", html)
        self.assertIn("renderSignalInvestigations", html)
        self.assertIn("showSignalInvestigationSources", html)
        self.assertIn("showSignalInvestigationEvents", html)
        self.assertIn("/api/signal-investigations", html)
        self.assertIn("/sources", html)
        self.assertIn("/events", html)
        self.assertIn('id="signalInvestigations"', html)
        self.assertIn("Hypothesis only", html)
        self.assertIn("Not approved for build", html)
        self.assertIn("Build readiness:", html)
        self.assertIn("Blocking reasons", html)
        self.assertIn("Type: ", html)
        self.assertIn("Claim verification: ", html)
        self.assertIn("Owner verify claim", html)
        self.assertIn("Structured records: ", html)
        self.assertIn("Source-domain candidates", html)
        self.assertIn("Federal contract-award records found", html)
        self.assertIn("Census CBP state rows matched", html)
        self.assertIn("Unclassified market participant leads created", html)
        self.assertIn("award_records", html)
        self.assertIn("census_state_rows", html)
        self.assertIn("scope_limitations", html)
        self.assertIn("naics_match_basis", html)
        self.assertIn("Annual payroll ($1,000)", html)
        self.assertIn("source_tier_candidate", html)
        self.assertIn("not qualified opportunities or businesses", html)
        self.assertIn("Run local evidence assessment", html)
        self.assertIn("/assess-auto", html)
        self.assertIn("runOpportunityAssessment", html)
        self.assertIn("View market participant leads", html)
        self.assertIn("/market-participants", html)
        self.assertIn("not verified suppliers, competitors, or partners", html)
        self.assertIn("naics_code_vintage", html)
        self.assertIn("/verify", html)
        self.assertIn("/fetches", html)
        self.assertIn("/api/action-audit", html)
        self.assertIn("/api/action-idempotency", html)
        self.assertIn("/api/external-action-intents?unresolved_only=false", html)
        self.assertIn('id="externalActionIntents"', html)
        self.assertIn("response was recorded, not independently reconciled", html)
        self.assertIn("/api/external-action-intents/reconcile", html)
        self.assertIn("Verify provider outcome", html)
        self.assertIn("Open recovered digital download", html)
        self.assertIn('data-intent-key', html)
        self.assertIn("reconciliation_evidence_hash", html)
        self.assertIn("Bootstrap priority:", html)
        self.assertIn("Every external action passes through ActionGateway", html)
        self.assertIn("payload-specific owner approval", html)
        self.assertIn('id="perfCreativity"', html)
        self.assertIn("recommended_management_action", html)
        self.assertIn("Independently reviewed work packages:", html)
        self.assertIn("Acceptance rate:", html)
        self.assertIn("Latest artifact review:", html)
        self.assertIn("Scorecard: ", html)
        self.assertIn('id="recordManagementAction"', html)
        self.assertIn("managementHistory", html)
        self.assertIn("/api/agent-performance/management-actions", html)
        self.assertIn("renderOpportunityManagerBoard", html)
        self.assertIn("/api/agency-manager/opportunity-board", html)
        self.assertIn("resolveStalledWork", html)
        self.assertIn("/resolve-stalled", html)
        self.assertIn("Manager reassign lead", html)
        self.assertIn("never automatically restarted", html)

    def test_inline_dashboard_script_parses(self):
        root = Path(__file__).resolve().parents[1]
        html = (root / "dashboard.html").read_text(encoding="utf-8")
        scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
        self.assertTrue(scripts, "Dashboard must contain its application script")
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8") as handle:
            handle.write("\n".join(scripts))
            handle.flush()
            result = subprocess.run(
                ["node", "--check", handle.name],
                capture_output=True, text=True, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
