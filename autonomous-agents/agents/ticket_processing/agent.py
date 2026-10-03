from typing import Any


async def begin_ticket_processing(tools: Any, ticket: dict) -> Any:
	move_to_in_progress = tools.get("jira", {}).get("moveStoryToInProgress")
	if move_to_in_progress is None:
		raise ValueError(
			"The ticket processing agent requires the Jira moveStoryToInProgress tool."
		)

	issue_key = ticket.get("key")
	if not issue_key:
		raise ValueError("Cannot process a Jira ticket without its issue key.")

	return await move_to_in_progress.ainvoke({"issue_key": issue_key})