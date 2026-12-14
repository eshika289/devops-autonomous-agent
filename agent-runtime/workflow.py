from typing import Any

from langgraph.graph import END, START, StateGraph
from langchain_openai import ChatOpenAI

from .agents.scope_evaluation.agent import evaluate_ticket_scope
from .agents.outcome_review.agent import (
	comment_out_of_scope_ticket,
	previous_ineligibility_comment,
	review_outcome_and_comment,
)
from .agents.investigation.agent import investigate_ticket
from .state import AgentState
from .utils import ALL_TOOLS, get_tools

GATEWAY_TOOL_SERVER_MAPPING = {
	"jenkins": [
		"getCurrentUser",
		"getJobsInFolder",
		"getFolders",
		"getLastBuildMetadata",
		"getConsoleText",
		"getJobConfig",
	],
	"jira": [
		"getOpenStories",
		"getIssue",
		"addComment",
		"moveStoryToInProgress",
	],
	"github": [
		"create_branch",
		"create_pull_request",
		"get_file_contents",
		"push_files",
		"search_repositories",
	],
	"aws": ["run_script", "aws___run_script"],
}

AGENT_TOOLS_MAPPING = {
	"scope_evaluation": {"jira": []},
	"investigation": {
		"jenkins": ALL_TOOLS,
		"github": ALL_TOOLS,
		"jira": ["moveStoryToInProgress"],
		"aws": ALL_TOOLS,
	},
	"outcome_review": {"jira": ["addComment"]},
}


def build_ticket_graph(
	model: ChatOpenAI,
	tools: dict[str, list[Any]],
) -> Any:
	def route_decision(state: AgentState) -> str:
		decision = state["current_decision"]
		if decision is None:
			raise ValueError("Cannot route a ticket before it has been evaluated.")
		return "investigation" if decision["candidate"] else "comment_not_eligible"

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
		my_tools = get_tools(tools, "investigation", AGENT_TOOLS_MAPPING)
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
		my_tools = get_tools(tools, "outcome_review", AGENT_TOOLS_MAPPING)
		result = await review_outcome_and_comment(
			model, ticket, decision, processing_result, my_tools
		)
		return {"final_result": result}

	async def comment_not_eligible_node(state: AgentState) -> dict:
		ticket = state["current_ticket"]
		decision = state["current_decision"]
		if ticket is None or decision is None:
			raise ValueError("Cannot comment without a current ticket and its evaluation.")
		my_tools = get_tools(tools, "outcome_review", AGENT_TOOLS_MAPPING)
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
			"investigation": "investigation",
			"comment_not_eligible": "comment_not_eligible",
		},
	)
	graph.add_edge("investigation", "outcome_review")
	graph.add_edge("outcome_review", END)
	graph.add_edge("comment_not_eligible", END)
	return graph.compile()


async def run_ticket_workflow(
	ticket: dict,
	model: ChatOpenAI,
	tools: dict[str, list[Any]],
) -> dict:
	previous_comment = previous_ineligibility_comment(ticket)
	if previous_comment:
		return {
			"current_ticket": ticket,
			"current_decision": None,
			"processing_result": None,
			"final_result": {
				"key": ticket["key"],
				"resolution_status": "skipped",
				"rationale": (
					"This ticket was previously marked not eligible; "
					"it was skipped without reevaluation or another Jira comment. "
					+ previous_comment
				),
			},
		}
	graph = build_ticket_graph(model, tools)
	return await graph.ainvoke(
		{
			"current_ticket": ticket,
			"current_decision": None,
			"processing_result": None,
			"final_result": None,
		}
	)
