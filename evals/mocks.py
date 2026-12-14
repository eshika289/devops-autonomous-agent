"""Scripted MCP tool doubles for deterministic and live-model agent runs."""

from copy import deepcopy
from typing import Any

from langchain_core.tools import BaseTool
from pydantic import PrivateAttr


class MockToolError(AssertionError):
	"""Raised when an agent call does not match the scripted mock responses."""


def _tool_schema(name: str) -> dict[str, Any]:
	"""Return a permissive JSON schema for binding mock tools to live models."""
	properties: dict[str, dict[str, str]] = {
		"issue_key": {"type": "string", "description": "Jira issue key"},
		"comment": {"type": "string", "description": "Comment text"},
		"job_path": {"type": "string", "description": "Jenkins job path"},
		"build_number": {"type": "integer", "description": "Jenkins build number"},
		"folder_path": {"type": "string", "description": "Folder path"},
		"job_name": {"type": "string", "description": "Job name"},
		"owner": {"type": "string", "description": "Repository owner"},
		"repo": {"type": "string", "description": "Repository name"},
		"repository": {"type": "string", "description": "Repository name"},
		"branch": {"type": "string", "description": "Branch name"},
		"head": {"type": "string", "description": "Pull request source branch"},
		"base": {"type": "string", "description": "Pull request target branch"},
		"from_branch": {"type": "string", "description": "Source branch for a new branch"},
		"message": {"type": "string", "description": "Commit message"},
		"path": {"type": "string", "description": "File or resource path"},
		"file_path": {"type": "string", "description": "Repository file path"},
		"content": {"type": "string", "description": "File contents"},
		"title": {"type": "string", "description": "Pull request title"},
		"body": {"type": "string", "description": "Pull request body"},
		"script": {"type": "string", "description": "Script to run"},
		"query": {"type": "string", "description": "GitHub repository search query"},
		"perPage": {"type": "integer", "description": "Maximum search results"},
		"files": {
			"type": "array",
			"description": "Files to commit, each with a path and content",
			"items": {
				"type": "object",
				"properties": {
					"path": {"type": "string"},
					"content": {"type": "string"},
				},
				"required": ["path", "content"],
			},
		},
	}
	required_fields: dict[str, tuple[str, ...]] = {
		"addComment": ("issue_key", "comment"),
		"getIssue": ("issue_key",),
		"getOpenStories": (),
		"moveStoryToInProgress": ("issue_key",),
		"create_branch": ("owner", "repo", "branch"),
		"create_pull_request": ("owner", "repo", "title", "head", "base"),
		"get_file_contents": ("owner", "repo"),
		"search_repositories": ("query",),
		"push_files": ("owner", "repo", "branch", "files", "message"),
		"run_script": ("script",),
		"aws___run_script": ("script",),
		"getJobsInFolder": ("folder_path",),
		"getFolders": ("folder_path",),
		"getCurrentUser": (),
		"getJobConfig": ("job_path",),
		"getLastBuildMetadata": ("job_path",),
		"getConsoleText": ("job_path",),
	}
	selected = required_fields.get(name)
	optional_fields = {
		"get_file_contents": ("path",),
		"getConsoleText": ("build_number",),
		"create_branch": ("from_branch",),
		"create_pull_request": ("body",),
		"search_repositories": ("perPage",),
	}
	optional = optional_fields.get(name, ())
	field_names = (*selected, *optional) if selected is not None else tuple(properties)
	return {
		"type": "object",
		"properties": {key: properties[key] for key in field_names},
		"required": list(selected) if selected is not None else [],
		"additionalProperties": False,
	}


class ScriptedMCPTool(BaseTool):
	"""LangChain-compatible tool that returns case-scripted responses."""

	server: str
	args_schema: dict[str, Any]
	_responses: list[dict[str, Any]] = PrivateAttr()
	_response_index: int = PrivateAttr(default=0)
	_call_log: list[dict[str, Any]] = PrivateAttr()

	def __init__(
		self,
		server: str,
		name: str,
		responses: list[dict[str, Any]],
		call_log: list[dict[str, Any]],
	) -> None:
		super().__init__(
			name=name,
			description=f"Mocked {server} MCP tool {name}.",
			server=server,
			args_schema=_tool_schema(name),
		)
		self._responses = deepcopy(responses)
		self._call_log = call_log

	async def _arun(self, **arguments: Any) -> Any:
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
		call["result"] = deepcopy(response["result"])
		return deepcopy(response["result"])

	def _run(self, **arguments: Any) -> Any:
		raise NotImplementedError("Mock MCP tools support asynchronous invocation only.")

	def assert_responses_consumed(self) -> None:
		remaining = len(self._responses) - self._response_index
		if remaining:
			raise MockToolError(
				f"{self.server}.{self.name} had {remaining} unconsumed scripted response(s)"
			)


class SafeFallbackMCPTool(BaseTool):
	"""LangChain-compatible no-op tool for unconfigured live-model calls."""

	server: str
	args_schema: dict[str, Any]
	_call_log: list[dict[str, Any]] = PrivateAttr()

	def __init__(self, server: str, name: str, call_log: list[dict[str, Any]]) -> None:
		super().__init__(
			name=name,
			description=f"Mocked {server} MCP tool {name}; performs no external action.",
			server=server,
			args_schema=_tool_schema(name),
		)
		self._call_log = call_log

	async def _arun(self, **arguments: Any) -> Any:
		result = {
			"error": "No case mock is configured; no external action was performed."
		}
		self._call_log.append(
			{
				"server": self.server,
				"tool": self.name,
				"arguments": deepcopy(arguments),
				"result": deepcopy(result),
			}
		)
		return result

	def _run(self, **arguments: Any) -> Any:
		raise NotImplementedError("Mock MCP tools support asynchronous invocation only.")

	def assert_responses_consumed(self) -> None:
		return None


class LiveScenarioMCPTool(BaseTool):
	"""Repeatable scenario response for live models with variable arguments."""

	server: str
	args_schema: dict[str, Any]
	_call_log: list[dict[str, Any]] = PrivateAttr()
	_responses: list[dict[str, Any]] = PrivateAttr()

	def __init__(
		self,
		server: str,
		name: str,
		responses: list[dict[str, Any]],
		call_log: list[dict[str, Any]],
	) -> None:
		super().__init__(
			name=name,
			description=f"Scenario mock for {server} MCP tool {name}; no external action is performed.",
			server=server,
			args_schema=_tool_schema(name),
		)
		self._call_log = call_log
		self._responses = deepcopy(responses)

	async def _arun(self, **arguments: Any) -> Any:
		call = {
			"server": self.server,
			"tool": self.name,
			"arguments": deepcopy(arguments),
		}
		self._call_log.append(call)
		for response in self._responses:
			expected_arguments = response.get("arguments")
			if expected_arguments is None or _contains(arguments, expected_arguments):
				result = deepcopy(response["result"])
				call["result"] = deepcopy(result)
				return result
		result = {"error": "No live scenario response matches these arguments."}
		call["result"] = deepcopy(result)
		return result

	def _run(self, **arguments: Any) -> Any:
		raise NotImplementedError("Mock MCP tools support asynchronous invocation only.")

	def assert_responses_consumed(self) -> None:
		return None


def build_mock_tools(
	case: dict[str, Any],
	tool_catalog: dict[str, list[str]] | None = None,
	include_live_mocks: bool = False,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
	"""Build server-grouped fake tools and their shared chronological call log."""
	call_log: list[dict[str, Any]] = []
	tools_by_server: dict[str, dict[str, Any]] = {}
	case_mocks = dict(case.get("mock_tools", {}))
	if include_live_mocks:
		live_mocks = case.get("live_mock_tools", {})
	else:
		live_mocks = {}
	for tool_key, responses in case_mocks.items():
		server, _, tool_name = tool_key.partition(".")
		tools_by_server.setdefault(server, {})[tool_name] = ScriptedMCPTool(
			server, tool_name, responses, call_log
		)
	for tool_key, responses in live_mocks.items():
		server, _, tool_name = tool_key.partition(".")
		tools_by_server.setdefault(server, {})[tool_name] = LiveScenarioMCPTool(
			server, tool_name, responses, call_log
		)
	for server, tool_names in (tool_catalog or {}).items():
		server_tools = tools_by_server.setdefault(server, {})
		for tool_name in tool_names:
			server_tools.setdefault(
				tool_name, SafeFallbackMCPTool(server, tool_name, call_log)
			)
	return tools_by_server, call_log


def assert_all_responses_consumed(tools_by_server: dict[str, dict[str, Any]]) -> None:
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
