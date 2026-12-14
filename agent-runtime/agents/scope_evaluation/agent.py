import json
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from ...utils import load_system_prompt


class TicketDecision(BaseModel):
	key: str = Field(description="The Jira issue key from the input ticket")
	candidate: bool = Field(
		description="Whether the ticket is suitable for autonomous DevOps work"
	)
	rationale: str = Field(description="Brief evidence-based reason for the decision")


class TicketEvaluation(BaseModel):
	decision: TicketDecision


async def evaluate_ticket_scope(model: ChatOpenAI, ticket: dict) -> dict:
	system_prompt = load_system_prompt("scope_evaluation")

	structured_model = model.with_structured_output(TicketEvaluation)
	result = await structured_model.ainvoke(
		[
			SystemMessage(content=system_prompt),
			HumanMessage(
				content=(
					"Evaluate only this ticket. Return exactly one decision using its "
					"Jira key exactly as provided.\nTicket:\n"
				)
				+ json.dumps(ticket, ensure_ascii=False, default=str)
			),
		]
	)

	key = str(ticket.get("key", "UNKNOWN"))
	decision = result.decision.model_dump()
	if decision["key"] != key:
		return {
			"key": key,
			"candidate": False,
			"rationale": (
				"The scope evaluator returned a different Jira key; "
				"defaulted to not eligible."
			),
		}
	return decision
