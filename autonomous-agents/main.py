import asyncio
import json
import os
from typing import Any, TypedDict

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph

from .state import AgentState

def validate_env_vars() -> None:
    required_vars = [
        "OPENAI_API_KEY",
    ]
    for var in required_vars:
        if not os.environ.get(var):
            raise SystemExit(f"Error: environment variable {var} is not set.")

async def main() -> None:
	validate_env_vars()

	mcp_client = MultiServerMCPClient(
		{
			"jira": {
				"transport": "streamable_http",
				"url": os.environ.get(
					"JIRA_MCP_URL", "http://localhost:3000/mcp/jira"
				),
			}
		}
	)
	jira_tools = await mcp_client.get_tools()
	get_open_stories = next(
		(tool for tool in jira_tools if tool.name == "getOpenStories"), None
	)
	if get_open_stories is None:
		raise RuntimeError("The Jira MCP server does not provide getOpenStories.")

	model = ChatOpenAI(model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"))

	async def collect_tickets(_: AgentState) -> dict[str, str]:
		tickets = await get_open_stories.ainvoke({})
		return {"ticket_data": json.dumps(tickets, ensure_ascii=False, default=str)}

	async def summarize_tickets(state: AgentState) -> dict[str, str]:
		response = await model.ainvoke(
			"Summarize these open Jira tickets for a support team. Give the total "
			"count, then concise bullets with each ticket key, title, current "
			"status, and notable details or blockers when present. Do not infer "
			"facts that are not in the ticket data. If there are no tickets, "
			"say that there are no open tickets.\n\n"
			f"Ticket data:\n{state['ticket_data']}"
		)
		content: Any = response.content
		if isinstance(content, list):
			content = "\n".join(
				str(part.get("text", part)) if isinstance(part, dict) else str(part)
				for part in content
			)
		return {"summary": str(content)}

	graph = StateGraph(AgentState)
	graph.add_node("collect_tickets", collect_tickets)
	graph.add_node("summarize_tickets", summarize_tickets)
	graph.add_edge(START, "collect_tickets")
	graph.add_edge("collect_tickets", "summarize_tickets")
	graph.add_edge("summarize_tickets", END)

	result = await graph.compile().ainvoke({"ticket_data": "", "summary": ""})
	print(result["summary"])


if __name__ == "__main__":
	asyncio.run(main())
