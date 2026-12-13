from pathlib import Path
from typing import Any

ALL_TOOLS = "ALL_TOOLS"


def load_system_prompt(agent_name: str) -> str:
    '''
    Loads an agent's system prompt from its agent directory.
    '''
    prompt_path = (
        Path(__file__).resolve().parent
        / "agents"
        / agent_name
        / "system_prompt.md"
    )
    return prompt_path.read_text(encoding="utf-8")

def validate_required_tools(
    agent_tools_mapping: dict[str, dict[str, str | list[str]]],
    tools_by_server: dict[str, list],
) -> None:
    '''
    Validates that all required tools for each agent are available in the provided list of tools.
    Raises a SystemExit if any required tool is missing.
    '''
    for agent_name, tool_mapping in agent_tools_mapping.items():
        for server, tool_names in tool_mapping.items():
            available_tool_names = {
                getattr(tool, "name", None) for tool in tools_by_server.get(server, [])
            }
            if tool_names == ALL_TOOLS:
                if not available_tool_names:
                    raise SystemExit(
                        f"Error: no tools are available from {server} MCP server for agent {agent_name}."
                    )
                continue
            for tool_name in tool_names:
                if tool_name not in available_tool_names:
                    raise SystemExit(
                        f"Error: tool {tool_name} from {server} MCP server required by agent {agent_name} is not available."
                    )

def get_tools(
    tools_by_server: dict[str, list],
    agent_name: str,
    agent_tools_mapping: dict[str, dict[str, str | list[str]]],
) -> dict[str, dict[str, Any]]:
    '''
    Selects an agent's tools from the list returned by the MCP client.
    '''
    selected_tools = {}
    tool_mapping = agent_tools_mapping.get(agent_name, {})
    for server, tool_selection in tool_mapping.items():
        available_tools_by_name = {
            getattr(tool, "name", None): tool
            for tool in tools_by_server.get(server, [])
        }
        if tool_selection == ALL_TOOLS:
            selected_tools[server] = available_tools_by_name
            continue

        selected_tools[server] = {}
        for tool_name in tool_selection:
            tool = available_tools_by_name.get(tool_name)
            if tool is None:
                raise ValueError(f"Required tool {tool_name} from {server} is unavailable.")
            selected_tools[server][tool_name] = tool
    return selected_tools
