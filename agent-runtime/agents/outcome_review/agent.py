import json
from typing import Any, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from ...utils import load_system_prompt

INELIGIBILITY_COMMENT_MARKER = (
	"this ticket is not eligible for the devops autonomous agent"
)


class PostEvaluation(BaseModel):
	resolution_status: Literal["resolved", "unable to resolve"]
	problem_identified: bool = Field(
		description="Whether the evidence establishes the underlying problem"
	)
	solution_next_steps: list[str] = Field(
		description="Concrete mitigation completed or remaining actions"
	)
	pull_request_required: bool = Field(
		description="Whether a repository code or configuration change is relevant"
	)
	rationale: str = Field(description="Evidence supporting the post-evaluation result")
	resolution_summary: str = Field(
		description="Concise summary of the verified outcome or remaining work"
	)


def previous_ineligibility_comment(ticket: dict) -> str | None:
	comments = ticket.get("comments", [])
	if not isinstance(comments, list):
		return None
	for comment in comments:
		if not isinstance(comment, dict):
			continue
		body = comment.get("body")
		if isinstance(body, str) and INELIGIBILITY_COMMENT_MARKER in body.casefold():
			return body
	return None


async def comment_out_of_scope_ticket(
	tools: dict[str, dict[str, Any]], ticket: dict, decision: dict
) -> Any:
	if decision.get("candidate", False):
		raise ValueError("Cannot post an ineligibility comment for an eligible ticket.")

	issue_key = ticket.get("key")
	if not issue_key:
		raise ValueError("Cannot comment on a Jira ticket without its issue key.")

	add_comment = tools.get("jira", {}).get("addComment")
	if add_comment is None:
		raise ValueError("The ticket commenting agent requires the Jira addComment tool.")

	title = ticket.get("summary") or ticket.get("title") or "Untitled ticket"
	rationale = decision.get("rationale") or "No eligibility rationale was provided."
	comment = (
		"This ticket is not eligible for the DevOps Autonomous Agent.\n\n"
		f"Ticket: {title}\n"
		f"Rationale: {rationale}"
	)
	return await add_comment.ainvoke({"issue_key": issue_key, "comment": comment})


def _created_pull_request_url(tool_results: list[dict]) -> str | None:
	for tool_result in tool_results:
		if tool_result.get("tool") != "create_pull_request":
			continue
		result = tool_result.get("result")
		if isinstance(result, dict):
			url = (
				result.get("html_url")
				or result.get("pull_request_url")
				or result.get("url")
			)
			if url:
				return str(url)
			if result.get("number"):
				return f"Pull request #{result['number']}"
		if isinstance(result, str) and "github.com" in result:
			return result.strip()
	return None


async def review_outcome_and_comment(
	model: ChatOpenAI,
	ticket: dict,
	decision: dict,
	processing_result: dict,
	tools: dict[str, dict[str, Any]],
) -> dict:
	issue_key = ticket.get("key")
	if not issue_key:
		raise ValueError("Cannot post-evaluate a Jira ticket without its issue key.")

	add_comment = tools.get("jira", {}).get("addComment")
	if add_comment is None:
		raise ValueError("The ticket commenting agent requires the Jira addComment tool.")

	tool_results = processing_result.get("tool_results", [])
	if not isinstance(tool_results, list):
		raise ValueError("Ticket processing returned invalid tool evidence.")
	evaluation_input = {
		"ticket": ticket,
		"scope_decision": decision,
		"processing_result": processing_result,
	}
	evaluator = model.with_structured_output(PostEvaluation)
	evaluation = await evaluator.ainvoke(
		[
			SystemMessage(content=load_system_prompt("outcome_review")),
			HumanMessage(
				content=json.dumps(evaluation_input, ensure_ascii=False, default=str)
			),
		]
	)
	result = evaluation if isinstance(evaluation, dict) else evaluation.model_dump()
	pull_request_url = _created_pull_request_url(tool_results)
	if any(
		item.get("tool") in {"push_files", "create_or_update_file", "create_pull_request"}
		for item in tool_results
	):
		result["pull_request_required"] = True
	if result["resolution_status"] == "resolved" and not result["problem_identified"]:
		result["resolution_status"] = "unable to resolve"
		result["rationale"] += " The underlying problem was not confirmed by the evidence."
	if result["resolution_status"] == "resolved" and not result["solution_next_steps"]:
		if pull_request_url:
			result["solution_next_steps"] = [
				"Review the pull request and merge it if approved."
			]
		else:
			result["resolution_status"] = "unable to resolve"
			result["rationale"] += " No concrete mitigation or next steps were verified."
	if result["pull_request_required"] and not pull_request_url:
		result["resolution_status"] = "unable to resolve"
		result["rationale"] += (
			" A repository change is relevant, but no successfully created pull request "
			"was returned by GitHub."
		)
	if processing_result.get("resource_not_found"):
		result["resolution_status"] = "unable to resolve"
		result["rationale"] += (
			" A required MCP resource returned 404, so resolution was not verified."
		)
	if processing_result.get("access_denied"):
		result["resolution_status"] = "unable to resolve"
		result["rationale"] += (
			" An MCP server denied access or scope, so resolution was not verified."
		)

	comment = (
		f"DevOps Autonomous Agent resolution status: {result['resolution_status']}\n\n"
		f"{result['resolution_summary']}\n\n"
		f"Problem identified: {result['problem_identified']}\n"
		"Solution/next steps: "
		f"{' ; '.join(result['solution_next_steps'])}\n"
		f"Rationale: {result['rationale']}\n"
		f"Pull request: {pull_request_url or 'not created / not required'}\n"
		f"Resolution MCP tool calls used: "
		f"{processing_result.get('resolution_tool_calls_used', 0)}/"
		f"{processing_result.get('maximum_resolution_tool_calls', 0)}."
	)
	comment_result = await add_comment.ainvoke(
		{"issue_key": issue_key, "comment": comment}
	)
	return {
		**result,
		"key": issue_key,
		"pull_request_url": pull_request_url,
		"jira_comment_result": comment_result,
	}
