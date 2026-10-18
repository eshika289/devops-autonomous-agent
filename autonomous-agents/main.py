import asyncio
import os

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI
from langsmith import traceable
from langgraph.graph import END, START, StateGraph

from .agents.ticket_evaluatation.agent import evaluate_tickets
from .agents.ticket_collection.agent import collect_tickets
from .agents.ticket_commenting.agent import (
	comment_ticket_not_eligible,
	previous_ineligibility_comment,
)
from .agents.ticket_processing.agent import begin_ticket_processing
from .agents.ticket_summarization.agent import summarize_ticket
from .state import AgentState
from .utils import ALL_TOOLS, validate_required_tools, get_tools

def validate_env_vars() -> None:
    required_vars = [
        "OPENAI_API_KEY",
		"JENKINS_MCP_TOKEN",
		"GITHUB_PERSONAL_ACCESS_TOKEN",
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

	mcp_client = MultiServerMCPClient(
		{
			"jenkins": {
				"transport": "streamable_http",
				"url": os.environ.get(
					"JENKINS_MCP_URL", "http://localhost:3000/mcp/jenkins"
				),
				"headers": {
					"Authorization": f"Bearer {os.environ['JENKINS_MCP_TOKEN']}"
				},
			},
			"jira": {
				"transport": "streamable_http",
				"url": os.environ.get(
					"JIRA_MCP_URL", "http://localhost:3000/mcp/jira"
				),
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
		"collect_tickets": {"jira": ["getOpenStories"]},
		"evaluate_ticket_candidates": {"jira": []},
		"begin_ticket_processing": {
			"jenkins": ALL_TOOLS,
			"github": ALL_TOOLS,
			"jira": ["moveStoryToInProgress", "addComment"],
			"aws": ALL_TOOLS,
		},
		"comment_ticket_not_eligible": {"jira": ["addComment"]},
		"summarize_ticket": {"jira": []},
	}
	validate_required_tools(agent_tools_mapping, tools)

	model = ChatOpenAI(model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"))

	async def collect_tickets_node(state: AgentState) -> dict[str, str]:
		my_tools = get_tools(tools, "collect_tickets", agent_tools_mapping)
		return await collect_tickets(my_tools, state)

	def get_next_ticket(state: AgentState) -> dict:
		pending_tickets = state["pending_tickets"]
		if not pending_tickets:
			return {"current_ticket": None, "current_decision": None}
		return {
			"pending_tickets": pending_tickets[1:],
			"current_ticket": pending_tickets[0],
			"current_decision": None,
			"processing_result": None,
		}

	def route_ticket(state: AgentState) -> str:
		ticket = state["current_ticket"]
		if ticket is None:
			return "finalize"
		if previous_ineligibility_comment(ticket):
			return "skip_previously_rejected"
		return "evaluate"

	def route_decision(state: AgentState) -> str:
		decision = state["current_decision"]
		if decision is None:
			raise ValueError("Cannot route a ticket before it has been evaluated.")
		return "process" if decision["candidate"] else "comment_not_eligible"

	async def evaluate_ticket_candidate(state: AgentState) -> dict:
		ticket = state["current_ticket"]
		if ticket is None:
			raise ValueError("Cannot evaluate without a current ticket.")
		decisions = await evaluate_tickets(model, [ticket])
		return {"current_decision": decisions[0]}

	async def begin_ticket_processing_node(state: AgentState) -> dict:
		ticket = state["current_ticket"]
		if ticket is None:
			raise ValueError("Cannot begin processing without a current ticket.")
		my_tools = get_tools(tools, "begin_ticket_processing", agent_tools_mapping)
		decision = state["current_decision"]
		if decision is None:
			raise ValueError("Cannot process a ticket before it has been evaluated.")
		result = await begin_ticket_processing(my_tools, ticket, decision, model)
		return {"processing_result": result}

	async def comment_not_eligible_node(state: AgentState) -> dict:
		ticket = state["current_ticket"]
		decision = state["current_decision"]
		if ticket is None or decision is None:
			raise ValueError("Cannot comment without a current ticket and its evaluation.")
		my_tools = get_tools(tools, "comment_ticket_not_eligible", agent_tools_mapping)
		await comment_ticket_not_eligible(my_tools, ticket, decision)
		return {}

	def skip_previously_rejected_ticket(state: AgentState) -> dict:
		ticket = state["current_ticket"]
		if ticket is None:
			raise ValueError("Cannot skip a ticket without a current ticket.")
		previous_comment = previous_ineligibility_comment(ticket)
		if previous_comment is None:
			raise ValueError("Ticket has no previous ineligibility comment to skip on.")
		rationale = previous_comment.partition("Rationale:")[2].strip()
		title = ticket.get("summary") or ticket.get("title") or "Untitled ticket"
		summary = (
			f"- {ticket['key']} - {title} - previously marked not eligible; "
			"skipped without reevaluation or another Jira comment."
		)
		if rationale:
			summary += f" Previous rationale: {rationale}"
		return {"ticket_summaries": [*state["ticket_summaries"], summary]}

	async def summarize_current_ticket(state: AgentState) -> dict:
		ticket = state["current_ticket"]
		decision = state["current_decision"]
		if ticket is None or decision is None:
			raise ValueError("Cannot summarize without a current ticket and its decision.")
		summary = await summarize_ticket(
			model, ticket, decision, state["processing_result"]
		)
		return {
			"ticket_summaries": [*state["ticket_summaries"], summary],
			"eligible_ticket_count": state["eligible_ticket_count"]
			+ int(decision["candidate"]),
		}

	def finalize_summary(state: AgentState) -> dict[str, str]:
		if not state["ticket_summaries"]:
			return {"summary": "There are no open tickets."}
		header = (
			f"Tickets: {len(state['ticket_summaries'])} total; "
			f"{state['eligible_ticket_count']} eligible for autonomous DevOps work."
		)
		return {"summary": f"{header}\n\n" + "\n\n".join(state["ticket_summaries"])}

	graph = StateGraph(AgentState)

	# Add nodes to the graph
	graph.add_node("collect_tickets", collect_tickets_node)
	graph.add_node("get_next_ticket", get_next_ticket)
	graph.add_node("evaluate_ticket_candidate", evaluate_ticket_candidate)
	graph.add_node("begin_ticket_processing", begin_ticket_processing_node)
	graph.add_node("comment_not_eligible", comment_not_eligible_node)
	graph.add_node("skip_previously_rejected", skip_previously_rejected_ticket)
	graph.add_node("summarize_current_ticket", summarize_current_ticket)
	graph.add_node("finalize_summary", finalize_summary)

	# Add edges to define the flow of execution
	graph.add_edge(START, "collect_tickets")
	graph.add_edge("collect_tickets", "get_next_ticket")
	graph.add_conditional_edges(
		"get_next_ticket",
		route_ticket,
		{
			"evaluate": "evaluate_ticket_candidate",
			"skip_previously_rejected": "skip_previously_rejected",
			"finalize": "finalize_summary",
		},
	)
	graph.add_conditional_edges(
		"evaluate_ticket_candidate",
		route_decision,
		{
			"process": "begin_ticket_processing",
			"comment_not_eligible": "comment_not_eligible",
		},
	)
	graph.add_edge("begin_ticket_processing", "summarize_current_ticket")
	graph.add_edge("comment_not_eligible", "summarize_current_ticket")
	graph.add_edge("skip_previously_rejected", "get_next_ticket")
	graph.add_edge("summarize_current_ticket", "get_next_ticket")
	graph.add_edge("finalize_summary", END)

	compiled_graph = graph.compile()

	@traceable(name="DevOps Autonomous Agent", run_type="chain")
	async def run_agent_graph() -> dict:
		return await compiled_graph.ainvoke(
			{
				"pending_tickets": [],
				"current_ticket": None,
				"current_decision": None,
				"processing_result": None,
				"ticket_summaries": [],
				"eligible_ticket_count": 0,
				"summary": "",
			},
			config={
				"metadata": {
					"agent_id": agent_id or "devops-support-agent",
					"environment": agent_environment or "local",
				},
			},
		)

	result = await run_agent_graph()
	print(result["summary"])
	


if __name__ == "__main__":
	asyncio.run(main())
