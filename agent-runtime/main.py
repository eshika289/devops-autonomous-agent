import asyncio
import json
import os

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI
from langsmith import traceable
from langgraph.graph import END, START, StateGraph

from .agents.scope_evaluation.agent import evaluate_ticket_scope
from .agents.outcome_review.agent import (
	comment_out_of_scope_ticket,
	review_outcome_and_comment,
	previous_ineligibility_comment,
)
from .agents.investigation.agent import investigate_ticket
from .state import AgentState
from .utils import ALL_TOOLS, validate_required_tools, get_tools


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


def validate_env_vars() -> None:
    required_vars = [
        "OPENAI_API_KEY",
		"MCP_GATEWAY_TOKEN",
		"GITHUB_PERSONAL_ACCESS_TOKEN",
		"JIRA_TICKET_JSON",
    ]
    for var in required_vars:
        if not os.environ.get(var):
            raise SystemExit(f"Error: environment variable {var} is not set.")

async def main() -> None:
	agent_id = os.environ.pop("LANGSMITH_AGENT_ID", None)
	agent_environment = os.environ.pop("LANGSMITH_AGENT_ENVIRONMENT", None)
	if agent_id:
		os.environ.setdefault("LANGSMITH_PROJECT", agent_id)
	validate_env_vars()
	ticket = load_ticket_payload()

	mcp_client = MultiServerMCPClient(
		{
			"jenkins": {
				"transport": "streamable_http",
				"url": os.environ.get(
						"MCP_GATEWAY_URL", "http://localhost:3000/mcp"
				),
				"headers": {
						"Authorization": f"Bearer {os.environ['MCP_GATEWAY_TOKEN']}"
				},
			},
			"jira": {
				"transport": "streamable_http",
				"url": os.environ.get(
						"MCP_GATEWAY_URL", "http://localhost:3000/mcp"
				),
					"headers": {
						"Authorization": f"Bearer {os.environ['MCP_GATEWAY_TOKEN']}"
					},
			},
			"github": {
				"transport": "stdio",
				"command": "docker",
				"args": [
					"run",
					"-i",
					"--rm",
					"-e",
					"GITHUB_PERSONAL_ACCESS_TOKEN",
					"ghcr.io/github/github-mcp-server:1.12.2",
				],
				"env": {
					"GITHUB_PERSONAL_ACCESS_TOKEN": os.environ[
						"GITHUB_PERSONAL_ACCESS_TOKEN"
					]
				},
			},
			"aws": {
				"transport": "stdio",
				"command": "uvx",
				"args": [
					"mcp-proxy-for-aws-cli@latest",
					"https://aws-mcp.us-east-1.api.aws/mcp",
					"--metadata",
					"AWS_REGION=us-east-1"
				],
				"env": {
					"AWS_PROFILE": "default"
				}
			},
		}
	)
	tools = {}
	for server_name in ("jenkins", "jira", "github", "aws"):
		try:
			tools[server_name] = await mcp_client.get_tools(server_name=server_name)
		except Exception as error:
			raise RuntimeError(
				f"Failed to initialize the {server_name} MCP server "
				f"({type(error).__name__}: {error})."
			) from error
	agent_tools_mapping = {
		"scope_evaluation": {"jira": []},
		"investigation": {
			"jenkins": ALL_TOOLS,
			"github": ALL_TOOLS,
			"jira": ["moveStoryToInProgress"],
			"aws": ALL_TOOLS,
		},
		"outcome_review": {"jira": ["addComment"]},
	}
	validate_required_tools(agent_tools_mapping, tools)

	model = ChatOpenAI(model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"))

	def route_decision(state: AgentState) -> str:
		decision = state["current_decision"]
		if decision is None:
			raise ValueError("Cannot route a ticket before it has been evaluated.")
		return "process" if decision["candidate"] else "comment_not_eligible"

	async def evaluate_scope_node(state: AgentState) -> dict:
		ticket = state["current_ticket"]
		if ticket is None:
			raise ValueError("Cannot evaluate without a current ticket.")
		decision = await evaluate_ticket_scope(model, ticket)
		return {"current_decision": decision}

	async def investigate_ticket_node(state: AgentState) -> dict:
		ticket = state["current_ticket"]
		if ticket is None:
			raise ValueError("Cannot investigate without a current ticket.")
		my_tools = get_tools(tools, "investigation", agent_tools_mapping)
		decision = state["current_decision"]
		if decision is None:
			raise ValueError("Cannot investigate a ticket before scope evaluation.")
		result = await investigate_ticket(my_tools, ticket, decision, model)
		return {"processing_result": result}

	async def review_outcome_node(state: AgentState) -> dict:
		ticket = state["current_ticket"]
		decision = state["current_decision"]
		processing_result = state["processing_result"]
		if ticket is None or decision is None or processing_result is None:
			raise ValueError(
				"Cannot review the outcome without the ticket and investigation evidence."
			)
		my_tools = get_tools(tools, "outcome_review", agent_tools_mapping)
		result = await review_outcome_and_comment(
			model, ticket, decision, processing_result, my_tools
		)
		return {"final_result": result}

	async def comment_not_eligible_node(state: AgentState) -> dict:
		ticket = state["current_ticket"]
		decision = state["current_decision"]
		if ticket is None or decision is None:
			raise ValueError("Cannot comment without a current ticket and its evaluation.")
		my_tools = get_tools(tools, "outcome_review", agent_tools_mapping)
		await comment_out_of_scope_ticket(my_tools, ticket, decision)
		return {
			"final_result": {
				"key": ticket["key"],
				"resolution_status": "not eligible",
				"rationale": decision["rationale"],
			}
		}

	graph = StateGraph(AgentState)
	graph.add_node("scope_evaluation", evaluate_scope_node)
	graph.add_node("investigation", investigate_ticket_node)
	graph.add_node("outcome_review", review_outcome_node)
	graph.add_node("comment_not_eligible", comment_not_eligible_node)
	graph.add_edge(START, "scope_evaluation")
	graph.add_conditional_edges(
		"scope_evaluation",
		route_decision,
		{
			"process": "investigation",
			"comment_not_eligible": "comment_not_eligible",
		},
	)
	graph.add_edge("investigation", "outcome_review")
	graph.add_edge("outcome_review", END)
	graph.add_edge("comment_not_eligible", END)
	compiled_ticket_graph = graph.compile()

	async def run_ticket(current_ticket: dict) -> dict:
		previous_comment = previous_ineligibility_comment(current_ticket)
		if previous_comment:
			return {
				"final_result": {
					"key": current_ticket["key"],
					"resolution_status": "skipped",
					"rationale": (
						"This ticket was previously marked not eligible; "
						"it was skipped without reevaluation or another Jira comment. "
						+ (previous_comment or "")
					),
				}
			}
		return await compiled_ticket_graph.ainvoke(
			{
				"current_ticket": current_ticket,
				"current_decision": None,
				"processing_result": None,
				"final_result": None,
			}
		)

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
