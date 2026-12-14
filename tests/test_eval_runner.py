"""Tests for golden-truth workflow evaluations."""

import unittest
from pathlib import Path

from evals.cases import load_case
from evals.run import evaluate_case


GOLDEN_TRUTH = Path(__file__).resolve().parents[1] / "evals" / "golden_truth"


class GoldenTruthWorkflowTests(unittest.TestCase):
	def test_all_cases_run_against_agent_and_match_expectations(self):
		for case_path in sorted(GOLDEN_TRUTH.rglob("*.json")):
			with self.subTest(case=case_path.name):
				report = evaluate_case(load_case(case_path))
				self.assertEqual(report["failures"], [])


if __name__ == "__main__":
	unittest.main()
