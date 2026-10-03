import json
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from ...utils import load_system_prompt


class TicketDecision(BaseModel):
	key: str = Field(description="The Jira issue key from the input ticket")
	candidate: bool = Field(
		description="Whether the ticket is suitable for autonomous DevOps work"
	)
	categories: list[Literal["jenkins", "github", "aws", "non_candidate"]] = Field(
		description="Every applicable category; use non_candidate by itself when not eligible"
	)
	rationale: str = Field(description="Brief evidence-based reason for the decision")


class TicketEvaluation(BaseModel):
	decisions: list[TicketDecision]


async def evaluate_tickets(
	model: ChatOpenAI, tickets: list[dict],
) -> list[dict]:
	if not tickets:
		return []

	system_prompt = load_system_prompt("ticket_eligibility.md")

	structured_model = model.with_structured_output(TicketEvaluation)
	result = await structured_model.ainvoke(
		[
			SystemMessage(content=system_prompt),
			HumanMessage(
				content=(
					"Return exactly one decision for every ticket in the input array. "
					"Copy each ticket key exactly as provided; do not omit, combine, "
					"rename, or add tickets. Preserve the input order.\n"
					"Tickets:\n"
				)
				+ json.dumps(tickets, ensure_ascii=False, default=str)
			),
		]
	)

	decisions_by_key = {}
	for decision in result.decisions:
		decisions_by_key.setdefault(decision.key, decision.model_dump())

	decisions = []
	for ticket in tickets:
		key = str(ticket.get("key", "UNKNOWN"))
		decision = decisions_by_key.get(key)
		if decision is None:
			decisions.append({
				"key": key,
				"candidate": False,
				"categories": ["non_candidate"],
				"rationale": "No decision was returned for this ticket; defaulted to not eligible.",
			})
			continue

		categories = list(dict.fromkeys(decision["categories"]))
		if decision["candidate"]:
			categories = [category for category in categories if category != "non_candidate"]
			if not categories:
				decision.update(
					candidate=False,
					categories=["non_candidate"],
					rationale="The eligibility response was inconsistent; defaulted to not eligible.",
				)
			else:
				decision["categories"] = categories
		else:
			decision["categories"] = ["non_candidate"]
		decisions.append(decision)

	return decisions
