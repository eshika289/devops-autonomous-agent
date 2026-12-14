import unittest
from dataclasses import dataclass

from evals.run import _load_workflow

_load_workflow()

from agent_runtime.utils import ALL_TOOLS, group_gateway_tools, validate_required_tools
from agent_runtime.workflow import GATEWAY_TOOL_SERVER_MAPPING


@dataclass
class FakeTool:
	name: str


class GatewayToolRoutingTests(unittest.TestCase):
	def test_groups_aggregated_gateway_catalog_by_configured_tool_names(self):
		gateway_tools = [
			FakeTool(tool_name)
			for tool_names in GATEWAY_TOOL_SERVER_MAPPING.values()
			for tool_name in tool_names
		]

		tools_by_server = group_gateway_tools(
			gateway_tools, GATEWAY_TOOL_SERVER_MAPPING
		)

		for server, tool_names in GATEWAY_TOOL_SERVER_MAPPING.items():
			with self.subTest(server=server):
				self.assertEqual(
					[tool.name for tool in tools_by_server[server]],
					tool_names,
				)

	def test_ignores_tools_not_configured_for_runtime(self):
		tools_by_server = group_gateway_tools(
			[FakeTool("getIssue"), FakeTool("unconfigured_tool")],
			GATEWAY_TOOL_SERVER_MAPPING,
		)

		self.assertEqual(
			[tool.name for tool in tools_by_server["jira"]],
			["getIssue"],
		)
		self.assertTrue(all(
			not server_tools
			for server, server_tools in tools_by_server.items()
			if server != "jira"
		))

	def test_groups_namespaced_aws_proxy_tool(self):
		tools_by_server = group_gateway_tools(
			[FakeTool("aws___run_script")],
			GATEWAY_TOOL_SERVER_MAPPING,
		)

		self.assertEqual(
			[tool.name for tool in tools_by_server["aws"]],
			["aws___run_script"],
		)

	def test_rejects_duplicate_tool_names_in_gateway_catalog(self):
		with self.assertRaisesRegex(ValueError, "duplicate MCP tool name"):
			group_gateway_tools(
				[FakeTool("getIssue"), FakeTool("getIssue")],
				GATEWAY_TOOL_SERVER_MAPPING,
			)

	def test_rejects_tool_names_assigned_to_multiple_servers(self):
		with self.assertRaisesRegex(ValueError, "assigned to multiple MCP servers"):
			group_gateway_tools(
				[],
				{"jira": ["same_tool"], "jenkins": ["same_tool"]},
			)

	def test_missing_optional_aws_tools_do_not_block_ticket_runtime(self):
		validate_required_tools(
			{"investigation": {"aws": ALL_TOOLS}},
			{"aws": []},
			optional_servers={"aws"},
		)

	def test_missing_optional_jenkins_tools_do_not_block_ticket_runtime(self):
		validate_required_tools(
			{
				"investigation": {
					"jenkins": ALL_TOOLS,
					"jira": ["moveStoryToInProgress"],
				}
			},
			{
				"jenkins": [],
				"jira": [FakeTool("moveStoryToInProgress")],
			},
			optional_servers={"jenkins"},
		)

	def test_missing_required_tools_still_block_runtime(self):
		with self.assertRaisesRegex(SystemExit, "no tools are available from aws"):
			validate_required_tools(
				{"investigation": {"aws": ALL_TOOLS}},
				{"aws": []},
			)


if __name__ == "__main__":
	unittest.main()
