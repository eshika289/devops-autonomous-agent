import json
from typing import Any

from ...state import AgentState


async def collect_tickets(tools: Any, _: AgentState) -> dict[str, Any]:
    get_open_stories = tools.get("jira", {}).get("getOpenStories")
    if get_open_stories is None:
        raise ValueError("The ticket collection agent requires the Jira getOpenStories tool.")

    response = await get_open_stories.ainvoke({})
    if isinstance(response, list) and response and all(
        isinstance(item, dict)
        and item.get("type") == "text"
        and isinstance(item.get("text"), str)
        for item in response
    ):
        decoded_tickets = []
        for item in response:
            try:
                content = json.loads(item["text"])
            except json.JSONDecodeError as error:
                raise ValueError(
                    "Jira getOpenStories returned MCP text content that is not valid JSON."
                ) from error
            if isinstance(content, list):
                decoded_tickets.extend(content)
            else:
                decoded_tickets.append(content)
        response = decoded_tickets

    if isinstance(response, dict):
        response = next(
            (
                response[field]
                for field in ("tickets", "stories", "issues", "data")
                if isinstance(response.get(field), list)
            ),
            response,
        )
    if not isinstance(response, list):
        raise ValueError(
            "Jira getOpenStories returned an unexpected response; expected a list "
            f"of tickets, got {type(response).__name__}. Check JIRA_MCP_URL."
        )

    tickets = []
    for index, ticket in enumerate(response):
        if not isinstance(ticket, dict):
            raise ValueError(
                f"Jira getOpenStories returned a non-object ticket at index {index}."
            )

        fields = ticket.get("fields")
        fields = fields if isinstance(fields, dict) else {}
        key = ticket.get("key") or ticket.get("issue_key") or ticket.get("issueKey")
        summary = ticket.get("summary") or ticket.get("title") or fields.get("summary")
        if not key or not summary:
            received_fields = ", ".join(sorted(ticket.keys())) or "none"
            raise ValueError(
                "Jira getOpenStories returned a ticket without a Jira key or title "
                f"(record {index}; fields: {received_fields}). Check that JIRA_MCP_URL "
                "points to the current Jira MCP server."
            )

        normalized_ticket = {**ticket, "key": str(key), "summary": str(summary)}
        for field in ("description", "status"):
            if field not in normalized_ticket and field in fields:
                normalized_ticket[field] = fields[field]
        if isinstance(normalized_ticket.get("status"), dict):
            normalized_ticket["status"] = normalized_ticket["status"].get("name")
        tickets.append(normalized_ticket)

    return {"pending_tickets": tickets}