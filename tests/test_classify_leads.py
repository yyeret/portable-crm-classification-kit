import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS_DIR))

from classify_leads import classify_funnel_bucket, company_context  # noqa: E402
from jev_client import ClaudeCliClient, accepted_choice  # noqa: E402


class TestClassifyLeads(unittest.TestCase):
    def test_funnel_bucket_gates_on_person_role_and_engagement(self):
        self.assertEqual(classify_funnel_bucket("fit", "buyer", True), "MQL")
        self.assertEqual(classify_funnel_bucket("adjacent", "influencer", False), "Pre-MQL")
        self.assertEqual(classify_funnel_bucket("fit", "other", True), "Skip (Non-Buyer Role)")
        self.assertEqual(classify_funnel_bucket("fit", "unknown", True), "Hold (Needs Role)")
        self.assertEqual(classify_funnel_bucket("peer_or_vendor", "buyer", True), "Skip (Non-Buyer)")
        self.assertEqual(classify_funnel_bucket("unknown", "buyer", True), "Hold (Needs Evidence)")

    def test_company_context_formats_present_crm_columns(self):
        row = {
            "industry": "Financial Services",
            "employees": "500",
            "company_description": "",
            "country": "US",
            "company_type": None,
        }
        self.assertEqual(company_context(row), "industry: Financial Services; employees: 500; country: US")
        self.assertEqual(company_context({}), "")

    def test_accepted_choice_confidence_gate(self):
        criteria = {"fit": "desc", "unknown": "desc"}
        self.assertEqual(accepted_choice({"choice": "fit", "confidence": 0.75}, criteria, 0.75), "fit")
        self.assertIsNone(accepted_choice({"choice": "fit", "confidence": 0.74}, criteria, 0.75))
        self.assertIsNone(accepted_choice({"choice": "unknown", "confidence": 0.99}, criteria, 0.75))

    def test_claude_cli_parses_event_stream_list(self):
        events = [
            {"type": "system", "subtype": "init"},
            {"type": "assistant", "message": "working"},
            {
                "type": "result",
                "structured_output": {
                    "answers": {"person_role": {"choice": "buyer", "confidence": 0.9}}
                },
            },
        ]
        mock_proc = unittest.mock.Mock(returncode=0, stdout=json.dumps(events), stderr="")
        with patch("jev_client.subprocess.run", return_value=mock_proc):
            res = ClaudeCliClient().classify(
                {"title": "VP Engineering"},
                {"person_role": {"criteria": {"buyer": "x", "unknown": "y"}}},
            )
        self.assertEqual(res["answers"]["person_role"]["choice"], "buyer")

    def test_claude_cli_parses_single_dict_payload(self):
        payload = {
            "type": "result",
            "structured_output": {
                "answers": {"person_role": {"choice": "influencer", "confidence": 0.8}}
            },
        }
        mock_proc = unittest.mock.Mock(returncode=0, stdout=json.dumps(payload), stderr="")
        with patch("jev_client.subprocess.run", return_value=mock_proc):
            res = ClaudeCliClient().classify(
                {"title": "Staff Engineer"},
                {"person_role": {"criteria": {"influencer": "x", "unknown": "y"}}},
            )
        self.assertEqual(res["answers"]["person_role"]["choice"], "influencer")


if __name__ == "__main__":
    unittest.main()
