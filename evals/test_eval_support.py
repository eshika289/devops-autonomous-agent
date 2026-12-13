import unittest
import asyncio
from pathlib import Path

from evals.assertions import check_expectations
from evals.cases import InvalidCaseError, load_case, validate_case
from evals.mocks import (
	MockToolError,
	assert_all_responses_consumed,
	build_mock_tools,
)


GOLDEN_TRUTH = Path(__file__).parent / "golden_truth"


class CaseLoadingTests(unittest.TestCase):
	def test_golden_truth_cases_validate(self):
		case_paths = sorted(GOLDEN_TRUTH.glob("*.json"))
		self.assertGreaterEqual(len(case_paths), 2)
		for case_path in case_paths:
			with self.subTest(case=case_path.name):
				case = load_case(case_path)
				self.assertIn("ticket", case["ticket_created"])

	def test_invalid_case_has_field_context(self):
		with self.assertRaisesRegex(InvalidCaseError, "missing required field 'ticket_created'"):
			validate_case(
				{
					"case_id": "broken",
					"description": "broken case",
					"tags": [],
					"mock_tools": {},
					"expect": {},
				},
				source="broken.json",
			)


class DeterministicAssertionTests(unittest.TestCase):
	def test_constraints_allow_intervening_calls_and_partial_arguments(self):
		failures = check_expectations(
			{
				"tool_calls": {
					"required": [
						{
							"server": "jira",
							"tool": "addComment",
							"arguments": {"issue_key": "OPS-101"},
						}
					],
					"forbidden": [{"server": "aws", "tool": "mutate_resource"}],
					"ordered": [[
						{"server": "jenkins", "tool": "getLastBuildMetadata"},
						{"server": "jenkins", "tool": "getConsoleText"},
					]],
				},
				"end_state": {"ticket.status": "In Progress"},
			},
			{
				"tool_calls": [
					{"server": "jenkins", "tool": "getLastBuildMetadata", "arguments": {}},
					{"server": "jira", "tool": "getIssue", "arguments": {"issue_key": "OPS-101"}},
					{"server": "jenkins", "tool": "getConsoleText", "arguments": {"build_number": 42}},
					{"server": "jira", "tool": "addComment", "arguments": {"issue_key": "OPS-101", "comment": "Evidence summary"}},
				],
				"end_state": {"ticket": {"status": "In Progress"}},
			},
		)
		self.assertEqual(failures, [])

	def test_reports_missing_forbidden_and_wrong_state(self):
		failures = check_expectations(
			{
				"tool_calls": {
					"required": [{"server": "jira", "tool": "addComment"}],
					"forbidden": [{"server": "github", "tool": "create_pull_request"}],
				},
				"end_state": {"effects.pull_request_created": False},
			},
			{
				"tool_calls": [
					{"server": "github", "tool": "create_pull_request", "arguments": {}}
				],
				"end_state": {"effects": {"pull_request_created": True}},
			},
		)
		self.assertEqual(len(failures), 3)

	def test_exact_trace_compares_full_arguments_and_order(self):
		failures = check_expectations(
			{
				"tool_calls": {
					"exact": [
						{
							"server": "jira",
							"tool": "addComment",
							"arguments": {"issue_key": "OPS-101", "comment": "Expected"},
						}
					]
				}
			},
			{
				"tool_calls": [
					{
						"server": "jira",
						"tool": "addComment",
						"arguments": {"issue_key": "OPS-101", "comment": "Actual"},
					}
				]
			},
		)
		self.assertEqual(len(failures), 1)
		self.assertIn("exact tool call trace mismatch", failures[0])


class ScriptedMockToolTests(unittest.TestCase):
	def test_mock_replays_results_and_records_calls_in_order(self):
		case = {
			"mock_tools": {
				"jira.getIssue": [{"arguments": {"issue_key": "OPS-101"}, "result": {"status": "Open"}}],
				"jenkins.getBuild": [{"result": {"result": "FAILURE"}}],
			}
		}
		tools, call_log = build_mock_tools(case)

		async def invoke_tools():
			jira_result = await tools["jira"]["getIssue"].ainvoke(
				{"issue_key": "OPS-101", "fields": ["status"]}
			)
			jenkins_result = await tools["jenkins"]["getBuild"].ainvoke({})
			assert_all_responses_consumed(tools)
			return jira_result, jenkins_result

		self.assertEqual(
			asyncio.run(invoke_tools()),
			({"status": "Open"}, {"result": "FAILURE"}),
		)
		self.assertEqual(
			[(call["server"], call["tool"]) for call in call_log],
			[("jira", "getIssue"), ("jenkins", "getBuild")],
		)

	def test_mock_rejects_argument_mismatch_and_unconsumed_responses(self):
		tools, _ = build_mock_tools(
			{
				"mock_tools": {
					"jira.getIssue": [
						{"arguments": {"issue_key": "OPS-101"}, "result": {"status": "Open"}},
						{"result": {"status": "Closed"}},
					]
				}
			}
		)

		async def invoke_wrong_arguments():
			await tools["jira"]["getIssue"].ainvoke({"issue_key": "OPS-999"})

		with self.assertRaisesRegex(MockToolError, "did not match"):
			asyncio.run(invoke_wrong_arguments())
		with self.assertRaisesRegex(MockToolError, "unconsumed"):
			assert_all_responses_consumed(tools)


if __name__ == "__main__":
	unittest.main()