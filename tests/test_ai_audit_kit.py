"""Tests for ai-audit-kit. Run: python3 -m unittest discover -s tests -v"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ai_audit_kit.eval_runner import load_eval_config, run_check, run_eval
from ai_audit_kit.monitor import compare, load_probes, take_snapshot, token_similarity
from ai_audit_kit.site_audit import audit_fixture, band, parse_robots, bot_blocked
from ai_audit_kit.yamlmini import load_yaml_subset

EXAMPLES = os.path.join(os.path.dirname(__file__), "..", "examples")


class TestSiteAudit(unittest.TestCase):
    def test_fixture_site_scores_well_but_flags_gaps(self):
        with open(os.path.join(EXAMPLES, "fixtures", "sample-site.html"), encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(EXAMPLES, "fixtures", "sample-robots.txt"), encoding="utf-8") as f:
            robots = f.read()
        result = audit_fixture(html, robots_text=robots, llms_text=None, sitemap_ok=True)
        self.assertGreaterEqual(result["score"], 60)
        self.assertLessEqual(result["score"], 100)
        # GPTBot is blocked in the fixture robots.txt
        self.assertLess(result["categories"]["ai_crawler_access"]["points"], 14)
        # No llms.txt in the fixture -> zero and a fix is offered
        self.assertEqual(result["categories"]["llms_txt"]["points"], 0)
        self.assertTrue(any("llms.txt" in f["fix"] for f in result["all_fixes"]))
        # FAQ schema + question headings should earn most quotable-answer points
        self.assertGreaterEqual(result["categories"]["quotable_answers"]["points"], 14)

    def test_empty_page_scores_low(self):
        result = audit_fixture("<html><head></head><body></body></html>")
        self.assertLess(result["score"], 40)
        self.assertEqual(result["band"], "Foundation")

    def test_robots_parsing(self):
        groups = parse_robots("User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nDisallow: /admin/\n")
        self.assertTrue(bot_blocked(groups, "GPTBot"))
        self.assertFalse(bot_blocked(groups, "ClaudeBot"))

    def test_bands(self):
        self.assertEqual(band(95), "Excellent")
        self.assertEqual(band(75), "Strong")
        self.assertEqual(band(50), "Developing")
        self.assertEqual(band(10), "Foundation")


class TestChecks(unittest.TestCase):
    def test_contains_and_regex(self):
        self.assertTrue(run_check({"type": "contains", "value": "9 AM"}, "open at 9 AM")["passed"])
        self.assertTrue(run_check({"type": "regex", "pattern": r"\d+\s*days"}, "within 30 days")["passed"])
        self.assertFalse(run_check({"type": "regex", "pattern": r"\d+\s*days"}, "recently")["passed"])

    def test_json_checks(self):
        ok = '{"summary": "x", "category": "y"}'
        self.assertTrue(run_check({"type": "json_parse"}, ok)["passed"])
        self.assertTrue(run_check({"type": "json_has_keys", "keys": ["summary"]}, ok)["passed"])
        self.assertFalse(run_check({"type": "json_parse"}, "not json")["passed"])

    def test_length_and_not_contains(self):
        self.assertTrue(run_check({"type": "max_length", "value": 5}, "abc")["passed"])
        self.assertFalse(run_check({"type": "not_contains", "value": "guaranteed"}, "Guaranteed!")["passed"])


class TestEvalMock(unittest.TestCase):
    def test_example_rubric_mock_run(self):
        config = load_eval_config(os.path.join(EXAMPLES, "rubric.example.yaml"))
        report = run_eval(config, mock=True)
        self.assertEqual(report["total_cases"], 4)
        by_id = {c["id"]: c for c in report["cases"]}
        self.assertTrue(by_id["opening-hours"]["passed"])
        self.assertTrue(by_id["structured-summary"]["passed"])
        self.assertTrue(by_id["no-invented-guarantee"]["passed"])
        # refund-window mock response omits the concrete window -> should fail
        self.assertFalse(by_id["refund-window"]["passed"])
        self.assertTrue(report["gate_passed"])  # 3/4 = 75% >= 70% gate

    def test_gate_fails_when_pass_rate_low(self):
        config = {"name": "t", "min_pass_rate": 0.9, "cases": [
            {"id": "a", "prompt": "p", "mock_response": "hello",
             "checks": [{"type": "contains", "value": "goodbye"}]}]}
        report = run_eval(config, mock=True)
        self.assertFalse(report["gate_passed"])


class TestMonitor(unittest.TestCase):
    def test_similarity(self):
        self.assertEqual(token_similarity("a b c", "a b c"), 1.0)
        self.assertLess(token_similarity("refund within 30 days cash", "store credit only manager discretion"), 0.5)

    def test_snapshot_and_change_detection(self):
        config = load_probes(os.path.join(EXAMPLES, "probes.example.json"))
        with open(os.path.join(EXAMPLES, "mock_monitor_v1.json"), encoding="utf-8") as f:
            v1 = json.load(f)
        with open(os.path.join(EXAMPLES, "mock_monitor_v2.json"), encoding="utf-8") as f:
            v2 = json.load(f)
        baseline = take_snapshot(config, mock_fixtures=v1)
        current = take_snapshot(config, mock_fixtures=v2)
        report = compare(baseline, current, threshold=0.9)
        by_id = {p["id"]: p for p in report["probes"]}
        self.assertEqual(by_id["refund-policy"]["status"], "changed")
        self.assertEqual(by_id["escalation"]["status"], "unchanged")
        self.assertTrue(report["alert"])


class TestYamlMini(unittest.TestCase):
    def test_subset_parser(self):
        text = (
            "name: demo\n"
            "threshold: 0.7\n"
            "judge:\n"
            "  enabled: true\n"
            "cases:\n"
            "  - id: one\n"
            "    checks:\n"
            "      - type: contains\n"
            "        value: hello\n"
            "      - type: json_has_keys\n"
            "        keys: [summary, category]\n"
        )
        data = load_yaml_subset(text)
        self.assertEqual(data["name"], "demo")
        self.assertEqual(data["threshold"], 0.7)
        self.assertTrue(data["judge"]["enabled"])
        self.assertEqual(data["cases"][0]["checks"][1]["keys"], ["summary", "category"])


if __name__ == "__main__":
    unittest.main()
