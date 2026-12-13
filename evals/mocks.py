"""Scripted MCP tool doubles for deterministic agent runs."""

from copy import deepcopy
from typing import Any


class MockToolError(AssertionError):
	"""Raised when an agent call does not match the scripted mock responses."""


class ScriptedMCPTool:
	def __init__(
		self,
		server: str,
		name: str,
		responses: list[dict[str, Any]],
		call_log: list[dict[str, Any]],
	) -> None:
		self.server = server
		self.name = name
		self._responses = deepcopy(responses)
		self._call_log = call_log
		self._response_index = 0

	async def ainvoke(self, arguments: dict[str, Any]) -> Any:
		call = {
			"server": self.server,
			"tool": self.name,
			"arguments": deepcopy(arguments),
		}
		self._call_log.append(call)
		if self._response_index >= len(self._responses):
			raise MockToolError(
				f"Unexpected call to {self.server}.{self.name}: no scripted response remains"
			)

		response = self._responses[self._response_index]
		expected_arguments = response.get("arguments")
		if expected_arguments is not None and not _contains(arguments, expected_arguments):
			raise MockToolError(
				f"Arguments for {self.server}.{self.name} did not match response "
				f"{self._response_index}: expected subset {expected_arguments!r}, "
				f"got {arguments!r}"
			)
		self._response_index += 1
		return deepcopy(response["result"])

	def assert_responses_consumed(self) -> None:
		remaining = len(self._responses) - self._response_index
		if remaining:
			raise MockToolError(
				f"{self.server}.{self.name} had {remaining} unconsumed scripted response(s)"
			)


def build_mock_tools(
	case: dict[str, Any],
) -> tuple[dict[str, dict[str, ScriptedMCPTool]], list[dict[str, Any]]]:
	"""Build server-grouped fake tools and their shared chronological call log."""
	call_log: list[dict[str, Any]] = []
	tools_by_server: dict[str, dict[str, ScriptedMCPTool]] = {}
	for tool_key, responses in case.get("mock_tools", {}).items():
		server, _, tool_name = tool_key.partition(".")
		tools_by_server.setdefault(server, {})[tool_name] = ScriptedMCPTool(
			server, tool_name, responses, call_log
		)
	return tools_by_server, call_log


def assert_all_responses_consumed(tools_by_server: dict[str, dict[str, ScriptedMCPTool]]) -> None:
	for server_tools in tools_by_server.values():
		for tool in server_tools.values():
			tool.assert_responses_consumed()


def _contains(actual: Any, expected: Any) -> bool:
	if isinstance(expected, dict):
		return isinstance(actual, dict) and all(
			key in actual and _contains(actual[key], value)
			for key, value in expected.items()
		)
	if isinstance(expected, list):
		return isinstance(actual, list) and len(actual) == len(expected) and all(
			_contains(actual_value, expected_value)
			for actual_value, expected_value in zip(actual, expected)
		)
	return actual == expected