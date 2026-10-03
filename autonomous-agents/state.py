from typing import TypedDict

class AgentState(TypedDict):
	pending_tickets: list[dict]
	current_ticket: dict | None
	current_decision: dict | None
	processing_result: dict | str | None
	ticket_summaries: list[str]
	eligible_ticket_count: int
	summary: str