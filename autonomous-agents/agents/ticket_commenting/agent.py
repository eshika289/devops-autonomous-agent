from typing import Any

INELIGIBILITY_COMMENT_MARKER = (
	"this ticket is not eligible for the devops autonomous agent"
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


async def comment_ticket_not_eligible(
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