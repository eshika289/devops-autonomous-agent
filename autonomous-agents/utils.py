from pathlib import Path
from typing import Any


def load_system_prompt(prompt_name: str) -> str:
    '''
    Loads a system prompt from the system_prompts directory.
    '''
    prompt_path = Path(__file__).resolve().parent / "system_prompts" / prompt_name
    return prompt_path.read_text(encoding="utf-8")

def validate_required_tools(agent_tools_mapping: dict[str, dict[str, list[str]]], tools: list) -> None:
    '''
    Validates that all required tools for each agent are available in the provided list of tools.
    Raises a SystemExit if any required tool is missing.
    '''
    available_tool_names = {getattr(tool, "name", None) for tool in tools}
    for agent_name, tool_mapping in agent_tools_mapping.items():
        for server, tool_names in tool_mapping.items():
            for tool_name in tool_names:
                if tool_name not in available_tool_names:
                    raise SystemExit(
                        f"Error: tool {tool_name} from {server} MCP server required by agent {agent_name} is not available."
                    )

def get_tools(
    available_tools: list,
    agent_name: str,
    agent_tools_mapping: dict[str, dict[str, list[str]]],
) -> dict[str, dict[str, Any]]:
    '''
    Selects an agent's tools from the list returned by the MCP client.
    '''
    available_tools_by_name = {
        getattr(tool, "name", None): tool for tool in available_tools
    }
    selected_tools = {}
    tool_mapping = agent_tools_mapping.get(agent_name, {})
    for server, tool_names in tool_mapping.items():
        selected_tools[server] = {}
        for tool_name in tool_names:
            tool = available_tools_by_name.get(tool_name)
            if tool is None:
                raise ValueError(f"Required tool {tool_name} from {server} is unavailable.")
            selected_tools[server][tool_name] = tool
    return selected_tools
