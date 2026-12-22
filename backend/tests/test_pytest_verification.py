"""
tests/test_pytest_verification.py
---------------------------------
Unit tests for deterministic pytest verification and Mistral test summarization.
Supports both unittest and pytest test runners.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.autofix.verification.pytest_runner import (
    parse_junit_xml,
    summarize_test_results_with_mistral,
)
from app.services.autofix.verification.signature_guard import verify_signature_invariance
from app.services.autofix.verification.frozen_tree import snapshot_directory, verify_tree_integrity
from app.services.autofix.apply_service import run_evidence_markdown


class TestPytestVerification(unittest.TestCase):
    def test_parse_junit_xml(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            xml_content = """<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testsuite name="pytest" tests="2" failures="1" errors="0">
    <testcase classname="test_pkg" name="test_reproduce_bug" time="0.05">
      <failure message="assert 100 == 75">AssertionError: assert 100 == 75</failure>
    </testcase>
    <testcase classname="test_pkg" name="test_happy_path" time="0.02" />
  </testsuite>
</testsuites>
"""
            xml_file = tmp_path / "junit.xml"
            xml_file.write_text(xml_content, encoding="utf-8")

            parsed = parse_junit_xml(xml_file)
            self.assertTrue(parsed["success"])
            self.assertEqual(parsed["total"], 2)
            self.assertEqual(parsed["passed_count"], 1)
            self.assertEqual(parsed["failed_count"], 1)
            self.assertFalse(parsed["all_passed"])

            failed = [t for t in parsed["tests"] if t["status"] == "failed"]
            self.assertEqual(len(failed), 1)
            self.assertEqual(failed[0]["name"], "test_reproduce_bug")
            self.assertIn("assert 100 == 75", failed[0]["message"])

    def test_summarize_test_results_with_mistral_success(self):
        junit_results = {
            "total": 3,
            "passed_count": 3,
            "failed_count": 0,
            "tests": [
                {"name": "test_reproduce_calc", "status": "passed"},
                {"name": "test_happy_path", "status": "passed"},
                {"name": "test_edge_case", "status": "passed"},
            ],
        }

        mock_client = MagicMock()
        mock_choice = MagicMock()
        mock_choice.message.content = "The fix successfully resolved the calculation bug in `calculate_total`. All 3 contracts passed with zero regressions."
        mock_client.chat.complete.return_value = MagicMock(choices=[mock_choice])

        with patch("app.services.autofix.verification.pytest_runner.get_mistral_client", return_value=mock_client):
            summary = summarize_test_results_with_mistral(
                test_file_path="tests/test_repro.py",
                junit_results=junit_results,
                component_name="calculate_total",
                target_file="src/billing.py",
                verification_level="reproduced_and_fixed",
            )

        self.assertIn("The fix successfully resolved the calculation bug", summary)
        mock_client.chat.complete.assert_called_once()

    def test_summarize_test_results_with_mistral_fallback_on_error(self):
        junit_results = {
            "total": 2,
            "passed_count": 2,
            "failed_count": 0,
            "tests": [
                {"name": "test_reproduce", "status": "passed"},
                {"name": "test_happy", "status": "passed"},
            ],
        }

        with patch("app.services.autofix.verification.pytest_runner.get_mistral_client", side_effect=RuntimeError("API offline")):
            summary = summarize_test_results_with_mistral(
                test_file_path="tests/test_repro.py",
                junit_results=junit_results,
                component_name="calculate_total",
                verification_level="reproduced_and_fixed",
            )

        self.assertIn("Automated Test Verification Passed", summary)
        self.assertIn("calculate_total", summary)
        self.assertIn("reproduced_and_fixed", summary)

    def test_run_evidence_markdown_formatting(self):
        run = {
            "run_id": "20261119T101500-abcdef12",
            "verification_level": "reproduced_and_fixed",
            "result": {
                "duration_ms": 42_000,
                "summary_text": "The patch verified the issue resolution.\nAll tests passed cleanly.",
                "tests": [{"nodeid": "tests/autofix/test_x.py::test_repro", "role": "repro",
                           "before": "failed (KeyError: 'id')", "after": "passed"}],
                "gates": [{"name": "Compiles", "passed": True, "skipped": False},
                          {"name": "No new undefined names", "passed": True, "skipped": True}],
            },
        }
        md = run_evidence_markdown(run)
        self.assertIn("Reproduced and fixed", md)
        self.assertIn("> The patch verified the issue resolution.", md)
        self.assertIn("| `tests/autofix/test_x.py::test_repro` | repro | failed (KeyError: 'id') | passed |", md)
        self.assertIn("Compiles ✅", md)
        self.assertIn("No new undefined names skipped", md)

    def test_signature_invariance_detects_parameter_addition(self):
        orig_code = "def process_payment(amount: float, card_id: str) -> bool:\n    return True\n"
        tampered_code = "def process_payment(amount: float, card_id: str, discount: float = 0.0) -> bool:\n    return True\n"

        passed, err = verify_signature_invariance(orig_code, tampered_code, "process_payment")
        self.assertFalse(passed)
        self.assertTrue("added parameter" in err.lower() or "signature" in err.lower())

    def test_frozen_tree_tampering_detection(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            test_file = tmp_path / "test_repro.py"
            test_file.write_text("def test_repro(): assert True\n", encoding="utf-8")
            target_file = tmp_path / "calculator.py"
            target_file.write_text("def add(a, b): return a + b\n", encoding="utf-8")

            snapshot = snapshot_directory(tmp_path)
            passed, violations = verify_tree_integrity(tmp_path, snapshot, permitted_target_file="calculator.py")
            self.assertTrue(passed)
            self.assertEqual(len(violations), 0)

            # Permitted edit to target file should still pass
            target_file.write_text("def add(a, b): return a + b + 0\n", encoding="utf-8")
            passed, violations = verify_tree_integrity(tmp_path, snapshot, permitted_target_file="calculator.py")
            self.assertTrue(passed)

            # Tampering with test file must fail
            test_file.write_text("def test_repro(): pass\n", encoding="utf-8")
            passed, violations = verify_tree_integrity(tmp_path, snapshot, permitted_target_file="calculator.py")
            self.assertFalse(passed)
            self.assertTrue(len(violations) > 0)


if __name__ == "__main__":
    unittest.main()


def test_rest_of_file_guard_rejects_rewrite_and_accepts_targeted_fix():
    from app.services.autofix.verification.signature_guard import verify_rest_of_file_untouched

    before = (
        "import os\n\n"
        "def deco(f):\n    return f\n\n"
        "@deco\n"
        "def target(x):\n    return f'{x:,.2f}'\n\n"
        "def other():\n    return 1\n"
    )
    rewrite = "def target(x):\n    return str(x)\n"
    ok, err = verify_rest_of_file_untouched(before, rewrite, "target")
    assert not ok and "other" in err and "decorators" in err

    targeted = before.replace("return f'{x:,.2f}'", "return f'{float(str(x).replace(\",\", \"\")):,.2f}'")
    assert targeted != before
    assert verify_rest_of_file_untouched(before, targeted + "\ndef _helper():\n    pass\n", "target") == (True, None)
