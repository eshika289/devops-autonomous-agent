import asyncio
import os

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph

from .agents.ticket_evaluatation.agent import evaluate_tickets
from .agents.ticket_collection.agent import collect_tickets
from .agents.ticket_processing.agent import begin_ticket_processing
from .agents.ticket_summarization.agent import summarize_ticket
from .state import AgentState
from .utils import load_system_prompt, validate_required_tools, get_tools

def validate_env_vars() -> None:
    required_vars = [
        "OPENAI_API_KEY",
    ]
    for var in required_vars:
        if not os.environ.get(var):
            raise SystemExit(f"Error: environment variable {var} is not set.")

async def main() -> None:
	validate_env_vars()

	mcp_client = MultiServerMCPClient(
		{
			"jira": {
				"transport": "streamable_http",
				"url": os.environ.get(
					"JIRA_MCP_URL", "http://localhost:3000/mcp/jira"
				),
			}
		}
	)
	tools = await mcp_client.get_tools()
	agent_tools_mapping = {
		"collect_tickets": {"jira": ["getOpenStories"]},
		"evaluate_ticket_candidates": {"jira": []},
		"begin_ticket_processing": {"jira": ["moveStoryToInProgress"]},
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
		return "finalize" if state["current_ticket"] is None else "evaluate"

	def route_decision(state: AgentState) -> str:
		decision = state["current_decision"]
		if decision is None:
			raise ValueError("Cannot route a ticket before it has been evaluated.")
		return "process" if decision["candidate"] else "summarize"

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
		result = await begin_ticket_processing(my_tools, ticket)
		return {"processing_result": result}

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
	graph.add_node("summarize_current_ticket", summarize_current_ticket)
	graph.add_node("finalize_summary", finalize_summary)

	# Add edges to define the flow of execution
	graph.add_edge(START, "collect_tickets")
	graph.add_edge("collect_tickets", "get_next_ticket")
	graph.add_conditional_edges(
		"get_next_ticket",
		route_ticket,
		{"evaluate": "evaluate_ticket_candidate", "finalize": "finalize_summary"},
	)
	graph.add_conditional_edges(
		"evaluate_ticket_candidate",
		route_decision,
		{"process": "begin_ticket_processing", "summarize": "summarize_current_ticket"},
	)
	graph.add_edge("begin_ticket_processing", "summarize_current_ticket")
	graph.add_edge("summarize_current_ticket", "get_next_ticket")
	graph.add_edge("finalize_summary", END)

	result = await graph.compile().ainvoke(
		{
			"pending_tickets": [],
			"current_ticket": None,
			"current_decision": None,
			"processing_result": None,
			"ticket_summaries": [],
			"eligible_ticket_count": 0,
			"summary": "",
		}
	)
	print(result["summary"])
	


if __name__ == "__main__":
	asyncio.run(main())
