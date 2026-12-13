import json
from typing import Any
from urllib.parse import unquote, urlparse

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from ...utils import load_system_prompt

MAX_RESOLUTION_TOOL_CALLS = 20


def _message_text(content: Any) -> str:
	if isinstance(content, list):
		return "\n".join(
			str(part.get("text", part)) if isinstance(part, dict) else str(part)
			for part in content
		)
	return str(content)


def _decode_tool_result(result: Any) -> Any:
	if isinstance(result, list) and result and all(
		isinstance(item, dict)
		and item.get("type") == "text"
		and isinstance(item.get("text"), str)
		for item in result
	):
		decoded = []
		for item in result:
			try:
				decoded.append(json.loads(item["text"]))
			except json.JSONDecodeError:
				decoded.append(item["text"])
		return decoded[0] if len(decoded) == 1 else decoded
	return result


def _build_reference(build_url: str) -> tuple[str, int] | None:
	segments = [
		unquote(segment)
		for segment in urlparse(build_url).path.split("/")
		if segment
	]
	job_names = []
	build_number = None
	index = 0
	while index < len(segments):
		if segments[index] != "job" or index + 1 >= len(segments):
			index += 1
			continue
		job_names.append(segments[index + 1])
		index += 2
		if index < len(segments) and segments[index].isdigit():
			build_number = int(segments[index])
			break
	if not job_names or build_number is None:
		return None
	return "/".join(job_names), build_number


async def investigate_ticket(
	tools: dict[str, dict[str, Any]],
	ticket: dict,
	decision: dict,
	model: ChatOpenAI,
) -> dict[str, Any]:
	jira_tools = tools.get("jira", {})
	move_to_in_progress = jira_tools.get("moveStoryToInProgress")
	if move_to_in_progress is None:
		raise ValueError("Ticket processing requires Jira moveStoryToInProgress.")

	issue_key = ticket.get("key")
	if not issue_key:
		raise ValueError("Cannot process a Jira ticket without its issue key.")

	resolution_tools = {
		tool_name: tool
		for server_name, server_tools in tools.items()
		if server_name != "jira"
		for tool_name, tool in server_tools.items()
	}
	if len(resolution_tools) != sum(
		len(server_tools)
		for server_name, server_tools in tools.items()
		if server_name != "jira"
	):
		raise ValueError("Resolution MCP servers contain duplicate tool names.")

	processing_result = await move_to_in_progress.ainvoke({"issue_key": issue_key})

	model_messages = [
		SystemMessage(content=load_system_prompt("investigation")),
		HumanMessage(
			content=(
				"Investigate this eligible Jira ticket using any relevant tools available from the connected MCP servers. "
				"Do not restrict investigation based on an initial domain guess; follow evidence when another integration is relevant.\n"
				f"Ticket:\n{json.dumps(ticket, ensure_ascii=False, default=str)}\n"
				f"Eligibility decision:\n{json.dumps(decision, ensure_ascii=False, default=str)}\n"
				"Jira processing result:\n"
				f"{json.dumps(processing_result, ensure_ascii=False, default=str)}"
			)
		),
	]
	tool_results = []
	tool_calls_used = 0
	resource_not_found = False
	access_denied = False
	bound_model = model.bind_tools(list(resolution_tools.values()))
	last_response = None

	while tool_calls_used < MAX_RESOLUTION_TOOL_CALLS:
		last_response = await bound_model.ainvoke(model_messages)
		model_messages.append(last_response)
		requested_calls = getattr(last_response, "tool_calls", []) or []
		if not requested_calls:
			break

		for requested_call in requested_calls:
			if tool_calls_used >= MAX_RESOLUTION_TOOL_CALLS:
				break
			tool_name = requested_call["name"]
			tool = resolution_tools.get(tool_name)
			arguments = requested_call.get("args", {})
			if tool_name == "getConsoleText" and any(
				item.get("tool") == "getConsoleText"
				and item.get("arguments") == arguments
				for item in tool_results
			):
				tool_output = {"note": "Console output for this build was already retrieved."}
				model_messages.append(
					ToolMessage(
						content=json.dumps(tool_output),
						tool_call_id=requested_call["id"],
					)
				)
				continue

			tool_calls_used += 1
			if tool is None:
				tool_output = {"error": f"Tool {tool_name} is not available to this agent."}
			else:
				try:
					tool_output = await tool.ainvoke(arguments)
				except Exception as error:
					tool_output = {"error": str(error)}
					if "404" in str(error) or "not found" in str(error).casefold():
						resource_not_found = True
					if any(
						marker in str(error).casefold()
						for marker in ("403", "unauthorized", "permission", "scope")
					):
						access_denied = True

			decoded_output = _decode_tool_result(tool_output)
			tool_results.append(
				{"tool": tool_name, "arguments": arguments, "result": decoded_output}
			)
			model_messages.append(
				ToolMessage(
					content=json.dumps(decoded_output, ensure_ascii=False, default=str),
					tool_call_id=requested_call["id"],
				)
			)

			if (
				tool_name == "getLastBuildMetadata"
				and isinstance(decoded_output, dict)
				and str(decoded_output.get("result", "")).upper() == "FAILURE"
			):
				build_reference = _build_reference(str(decoded_output.get("url", "")))
				console_tool = resolution_tools.get("getConsoleText")
				if build_reference and console_tool is not None:
					if tool_calls_used < MAX_RESOLUTION_TOOL_CALLS:
						job_path, build_number = build_reference
						console_arguments = {
							"job_path": job_path,
							"build_number": build_number,
						}
						tool_calls_used += 1
						try:
							console_output = await console_tool.ainvoke(console_arguments)
						except Exception as error:
							console_output = {"error": str(error)}
							if "404" in str(error) or "not found" in str(error).casefold():
								resource_not_found = True
							if any(
								marker in str(error).casefold()
								for marker in ("403", "unauthorized", "permission", "scope")
							):
								access_denied = True
						decoded_console = _decode_tool_result(console_output)
						tool_results.append(
							{
								"tool": "getConsoleText",
								"arguments": console_arguments,
								"result": decoded_console,
							}
						)
						model_messages.append(
							HumanMessage(
								content=(
									"Automatically retrieved the failed Jenkins build console. "
									"Analyze this output before choosing any further tools or assessing resolution:\n"
									+ json.dumps(decoded_console, ensure_ascii=False, default=str)
								)
							)
						)

			if resource_not_found or access_denied:
				break

		if tool_calls_used >= MAX_RESOLUTION_TOOL_CALLS or resource_not_found or access_denied:
			break

	return {
		"agent_last_response": _message_text(last_response.content) if last_response else "",
		"resolution_tool_calls_used": tool_calls_used,
		"maximum_resolution_tool_calls": MAX_RESOLUTION_TOOL_CALLS,
		"resource_not_found": resource_not_found,
		"access_denied": access_denied,
		"tool_results": tool_results,
		"jira_processing_result": processing_result,
	}