from typing import Any

from langchain_openai import ChatOpenAI

from ...utils import load_system_prompt


async def summarize_ticket(
	model: ChatOpenAI,
	ticket: dict,
	decision: dict,
	processing_result: dict | str | None = None,
) -> str:
	key = ticket.get("key", "UNKNOWN")
	title = ticket.get("summary") or ticket.get("title") or "Untitled ticket"
	if not decision.get("candidate", False):
		rationale = decision.get("rationale") or "No rationale provided."
		return f"- {key} - {title} - not eligible. Rationale: {rationale}"

	response = await model.ainvoke(
		f"{load_system_prompt('summary.md')}\n\n"
		f"Ticket data:\n{ticket!r}\n\n"
		f"Eligibility decision:\n{decision!r}\n\n"
		f"Jira processing result:\n{processing_result!r}"
	)
	content: Any = response.content
	if isinstance(content, list):
		content = "\n".join(
			str(part.get("text", part)) if isinstance(part, dict) else str(part)
			for part in content
		)
	return str(content)