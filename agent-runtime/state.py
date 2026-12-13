from typing import TypedDict

class AgentState(TypedDict):
	current_ticket: dict | None
	current_decision: dict | None
	processing_result: dict | None
	final_result: dict | None