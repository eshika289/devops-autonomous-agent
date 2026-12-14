import asyncio
import json
import os

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI
from langsmith import traceable

from .utils import group_gateway_tools, validate_required_tools
from .workflow import (
	GATEWAY_TOOL_SERVER_MAPPING,
	AGENT_TOOLS_MAPPING,
	run_ticket_workflow,
)


def load_ticket_payload() -> dict:
	ticket_json = os.environ.get("JIRA_TICKET_JSON")
	if not ticket_json:
		raise SystemExit(
			"Error: JIRA_TICKET_JSON must contain the full JSON payload for one Jira ticket."
		)
	try:
		ticket = json.loads(ticket_json)
	except json.JSONDecodeError as error:
		raise SystemExit(f"Error: JIRA_TICKET_JSON is not valid JSON: {error}") from error
	if not isinstance(ticket, dict):
		raise SystemExit("Error: JIRA_TICKET_JSON must contain a JSON object.")

	fields = ticket.get("fields")
	fields = fields if isinstance(fields, dict) else {}
	key = ticket.get("key") or ticket.get("issue_key") or ticket.get("issueKey")
	summary = ticket.get("summary") or ticket.get("title") or fields.get("summary")
	if not key or not summary:
		raise SystemExit(
			"Error: JIRA_TICKET_JSON must include a Jira key and summary/title."
		)

	normalized_ticket = {**ticket, "key": str(key), "summary": str(summary)}
	for field in ("description", "status"):
		if field not in normalized_ticket and field in fields:
			normalized_ticket[field] = fields[field]
	if isinstance(normalized_ticket.get("status"), dict):
		normalized_ticket["status"] = normalized_ticket["status"].get("name")
	comments = normalized_ticket.get("comments")
	if not isinstance(comments, list):
		comment_data = fields.get("comment")
		if isinstance(comment_data, dict) and isinstance(comment_data.get("comments"), list):
			comments = comment_data["comments"]
	if isinstance(comments, list):
		normalized_ticket["comments"] = [
			{
				**comment,
				"body": _adf_to_text(comment.get("body")),
			}
			for comment in comments
			if isinstance(comment, dict)
		]
	return normalized_ticket


def normalize_ticket(ticket: dict) -> dict:
	fields = ticket.get("fields")
	fields = fields if isinstance(fields, dict) else {}
	key = ticket.get("key") or ticket.get("issue_key") or ticket.get("issueKey")
	summary = ticket.get("summary") or ticket.get("title") or fields.get("summary")
	if not key or not summary:
		raise ValueError("Jira getIssue returned a ticket without its key or summary.")

	normalized_ticket = {**ticket, "key": str(key), "summary": str(summary)}
	for field in ("description", "status"):
		if field not in normalized_ticket and field in fields:
			normalized_ticket[field] = fields[field]
	if isinstance(normalized_ticket.get("status"), dict):
		normalized_ticket["status"] = normalized_ticket["status"].get("name")
	return normalized_ticket


def decode_jira_tool_result(result: object) -> dict:
	if isinstance(result, list) and result and all(
		isinstance(item, dict)
		and item.get("type") == "text"
		and isinstance(item.get("text"), str)
		for item in result
	):
		try:
			decoded = [json.loads(item["text"]) for item in result]
		except json.JSONDecodeError as error:
			raise ValueError("Jira getIssue returned invalid JSON text.") from error
		if len(decoded) == 1 and isinstance(decoded[0], dict):
			return decoded[0]
		raise ValueError("Jira getIssue returned an unexpected text response.")
	if not isinstance(result, dict):
		raise ValueError(
			f"Jira getIssue returned {type(result).__name__}; expected a ticket object."
		)
	return result


def _adf_to_text(value: object) -> str:
	if isinstance(value, str):
		return value
	if isinstance(value, list):
		return "".join(_adf_to_text(item) for item in value)
	if not isinstance(value, dict):
		return ""
	if value.get("type") == "text":
		return str(value.get("text", ""))
	if value.get("type") == "hardBreak":
		return "\n"
	return "".join(_adf_to_text(item) for item in value.get("content", []))


def load_gateway_token() -> str:
	token_file = os.environ.get(
		"MCP_GATEWAY_TOKEN_FILE", "/run/secrets/mcp_gateway_token"
	)
	try:
		with open(token_file, encoding="utf-8") as file:
			token = file.read().strip()
	except OSError as error:
		raise SystemExit(
			f"Error: cannot read the MCP gateway token file at {token_file}: {error}"
		) from error
	if not token:
		raise SystemExit(f"Error: MCP gateway token file at {token_file} is empty.")
	return token


def _find_http_status(error: BaseException) -> int | None:
	response = getattr(error, "response", None)
	status_code = getattr(response, "status_code", None)
	if isinstance(status_code, int):
		return status_code
	if isinstance(error, BaseExceptionGroup):
		for nested_error in error.exceptions:
			status_code = _find_http_status(nested_error)
			if status_code is not None:
				return status_code
	return None


def _mcp_initialization_error(server_name: str, error: Exception) -> RuntimeError:
	status_code = _find_http_status(error)
	if status_code == 401:
		return RuntimeError(
			f"Failed to authenticate with the MCP gateway while initializing "
			f"{server_name} (HTTP 401). The launcher obtained a fresh session "
			"token; verify the Keycloak issuer/audience configuration and gateway "
			"realm settings."
		)
	if status_code == 403:
		return RuntimeError(
			f"The MCP gateway denied access while initializing {server_name} "
			"(HTTP 403). Check that the token has the agentgateway audience, "
			"the configured agent role, and any required Jenkins folder role."
		)
	return RuntimeError(
		f"Failed to initialize the {server_name} MCP server "
		f"({type(error).__name__}: {error})."
	)


async def main() -> None:
	agent_id = os.environ.pop("LANGSMITH_AGENT_ID", None)
	agent_environment = os.environ.pop("LANGSMITH_AGENT_ENVIRONMENT", None)
	if agent_id:
		os.environ.setdefault("LANGSMITH_PROJECT", agent_id)
	gateway_token = load_gateway_token()
	ticket_json = os.environ.get("JIRA_TICKET_JSON")
	issue_key = os.environ.get("JIRA_ISSUE_KEY")
	if not ticket_json and not issue_key:
		raise SystemExit("Error: set JIRA_ISSUE_KEY or JIRA_TICKET_JSON.")

	mcp_client = MultiServerMCPClient(
		{
			"gateway": {
				"transport": "streamable_http",
				"url": os.environ.get(
					"MCP_GATEWAY_URL", "http://agentgateway:3000/mcp"
				),
				"headers": {
					"Authorization": f"Bearer {gateway_token}"
				},
			},
		}
	)
	gateway_tools = []
	last_gateway_error = None
	requires_issue_tool = not ticket_json
	for attempt in range(15):
		try:
			gateway_tools = await mcp_client.get_tools(server_name="gateway")
			last_gateway_error = None
		except Exception as error:
			last_gateway_error = error
		if not requires_issue_tool or any(
			getattr(tool, "name", None) == "getIssue" for tool in gateway_tools
		):
			break
		if attempt < 14:
			await asyncio.sleep(1)
	if requires_issue_tool and not any(
		getattr(tool, "name", None) == "getIssue" for tool in gateway_tools
	):
		if last_gateway_error is not None:
			raise _mcp_initialization_error(
				"gateway", last_gateway_error
			) from last_gateway_error
		available_names = sorted(
			getattr(tool, "name", "<unnamed>") for tool in gateway_tools
		)
		raise RuntimeError(
			"The Jira MCP gateway did not expose getIssue after waiting for local "
			f"MCP targets to become ready. Tools returned: {available_names}."
		)
	tools = group_gateway_tools(gateway_tools, GATEWAY_TOOL_SERVER_MAPPING)
	if ticket_json:
		ticket = load_ticket_payload()
	else:
		jira_tools = {getattr(tool, "name", None): tool for tool in tools["jira"]}
		get_issue = jira_tools.get("getIssue")
		if get_issue is None:
			raise RuntimeError(
				"The Jira MCP gateway does not expose getIssue; update the gateway "
				"and grant the configured agent role access."
			)
		fetched_ticket = normalize_ticket(
			decode_jira_tool_result(
				await get_issue.ainvoke({"issue_key": issue_key})
			)
		)
		if fetched_ticket["key"].casefold() != issue_key.casefold():
			raise ValueError(
				f"Jira getIssue returned {fetched_ticket['key']} when "
				f"{issue_key} was requested."
			)
		ticket = fetched_ticket
	validate_required_tools(
		AGENT_TOOLS_MAPPING,
		tools,
		optional_servers={"aws", "jenkins"},
	)

	model = ChatOpenAI(
		model=os.environ.get("OPENAI_MODEL", "openai/gpt-4o-mini"),
		api_key=gateway_token,
		base_url=os.environ.get(
			"MCP_GATEWAY_LLM_URL", "http://agentgateway:4000/v1"
		),
	)

	async def run_ticket(current_ticket: dict) -> dict:
		return await run_ticket_workflow(current_ticket, model, tools)

	ticket_trace = traceable(
		name=str(ticket["key"]),
		run_type="chain",
		metadata={
			"agent_id": agent_id or "devops-support-agent",
			"environment": agent_environment or "local",
			"ticket_key": str(ticket["key"]),
		},
	)(run_ticket)
	result = await ticket_trace(ticket)
	print(json.dumps(result["final_result"], ensure_ascii=False, default=str))
	


if __name__ == "__main__":
	asyncio.run(main())
