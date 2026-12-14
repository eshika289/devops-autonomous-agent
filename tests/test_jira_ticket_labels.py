import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from evals.run import _load_workflow

_load_workflow()

from agent_runtime.main import normalize_ticket


JIRA_SERVER_PATH = (
	Path(__file__).resolve().parents[1]
	/ "agent-gateway"
	/ "mcp"
	/ "jira"
	/ "server.py"
)
os.environ.setdefault("JIRA_API_TOKEN", "test-token")
SPEC = importlib.util.spec_from_file_location("jira_mcp_server", JIRA_SERVER_PATH)
if SPEC is None or SPEC.loader is None:
	raise RuntimeError("Could not load Jira MCP server module for tests.")
jira_server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(jira_server)


class JiraTicketLabelTests(unittest.TestCase):
	def test_get_issue_returns_labels_for_session_scope_issuer(self):
		with patch.object(
			jira_server,
			"jira_request",
			return_value={
				"key": "OPS-123",
				"fields": {
					"summary": "Investigate build",
					"labels": ["APP-01", "APP-02"],
					"status": {"name": "Open"},
				},
			},
		) as jira_request:
			issue = jira_server.get_issue("OPS-123")

		self.assertEqual(issue["labels"], ["APP-01", "APP-02"])
		self.assertEqual(
			jira_request.call_args.kwargs["params"]["fields"],
			"summary,description,status,comment,labels",
		)
		self.assertEqual(normalize_ticket(issue)["labels"], ["APP-01", "APP-02"])

if __name__ == "__main__":
	unittest.main()
