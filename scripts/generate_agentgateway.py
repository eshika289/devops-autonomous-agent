"""Generate Agentgateway policy from declarative agent identity files."""

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IDENTITIES_DIR = ROOT / "agent-gateway" / "agent_identities"
TEMPLATE = ROOT / "agent-gateway" / "gateway" / "agentgateway.yaml.template"
OUTPUT = ROOT / "agent-gateway" / ".local" / "generated" / "agentgateway.yaml"
AGENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
ROLE_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")
FOLDER_PATTERN = re.compile(r"^APP-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
ALLOWED_TARGETS = {"jira", "jenkins", "github", "aws"}
MARKER_MODELS = "# AGENT_MODEL_POLICIES"
MARKER_TOOLS = "# AGENT_TOOL_POLICIES"


def load_config() -> tuple[list[dict], list[str]]:
	agents = []
	for path in sorted(IDENTITIES_DIR.glob("*.json")):
		if path.name == "jenkins_folder_allowlist.json":
			continue
		with path.open(encoding="utf-8") as file:
			agent = json.load(file)
		if not isinstance(agent, dict):
			raise ValueError(f"{path.name} must contain a JSON object.")
		agent_id = agent.get("id")
		role = agent.get("role")
		username = agent.get("keycloak_username")
		models = agent.get("models")
		default_model = agent.get("default_model")
		tools = agent.get("tools")
		if (
			not isinstance(agent_id, str)
			or not AGENT_ID_PATTERN.fullmatch(agent_id)
			or path.stem != agent_id
		):
			raise ValueError(f"{path.name}: id must match its filename.")
		if (
			not isinstance(role, str)
			or not ROLE_PATTERN.fullmatch(role)
			or role.startswith("jenkins-")
		):
			raise ValueError(f"{path.name}: invalid Keycloak role.")
		if not isinstance(username, str) or not ROLE_PATTERN.fullmatch(username):
			raise ValueError(f"{path.name}: invalid Keycloak username.")
		if (
			not isinstance(models, list)
			or not models
			or any(not isinstance(model, str) or not model.startswith("openai/") for model in models)
			or default_model not in models
		):
			raise ValueError(f"{path.name}: default_model must be in the models list.")
		if not isinstance(tools, dict):
			raise ValueError(f"{path.name}: tools must be an object.")
		for target, tool_names in tools.items():
			if target not in ALLOWED_TARGETS or not isinstance(tool_names, list):
				raise ValueError(f"{path.name}: invalid MCP target {target!r}.")
			if any(
				not isinstance(tool, str)
				or not re.fullmatch(r"[A-Za-z0-9_.-]+", tool)
				for tool in tool_names
			):
				raise ValueError(f"{path.name}: invalid tool name configured for {target}.")
		agents.append(agent)
	if not agents:
		raise ValueError(f"No agent identity JSON files found in {IDENTITIES_DIR}.")
	ids = [agent["id"] for agent in agents]
	roles = [agent["role"] for agent in agents]
	usernames = [agent["keycloak_username"] for agent in agents]
	if len(set(ids)) != len(ids) or len(set(roles)) != len(roles) or len(set(usernames)) != len(usernames):
		raise ValueError("Agent IDs, Keycloak roles, and usernames must be unique.")

	allowlist_path = IDENTITIES_DIR / "jenkins_folder_allowlist.json"
	with allowlist_path.open(encoding="utf-8") as file:
		allowlist_config = json.load(file)
	folders = allowlist_config.get("allowed_jenkins_folders")
	if (
		not isinstance(folders, list)
		or any(not isinstance(folder, str) or not FOLDER_PATTERN.fullmatch(folder) for folder in folders)
	):
		raise ValueError("Jenkins folder allowlist contains invalid entries.")
	return agents, sorted(set(folders))


def yaml_string(value: str) -> str:
	return json.dumps(value, ensure_ascii=True)


def render(agents: list[dict]) -> str:
	model_roles: dict[str, set[str]] = {}
	tool_rules = []
	for agent in agents:
		role = agent["role"]
		for model in agent["models"]:
			model_roles.setdefault(model, set()).add(role)
		for target, tools in sorted(agent["tools"].items()):
			if not tools:
				continue
			rule = (
				f'{yaml_string(role)} in jwt.realm_access.roles &&\n'
				f'            mcp.tool.target == {yaml_string(target)} &&\n'
				f"            mcp.tool.name in {json.dumps(sorted(set(tools)))}"
			)
			if target == "jenkins":
				rule += ' &&\n            jwt.realm_access.roles.exists(role, role.startsWith("jenkins-"))'
			tool_rules.append("        - allow: >-\n            " + rule.replace("\n", "\n            "))

	model_entries = []
	for model, roles in sorted(model_roles.items()):
		entry = [
			f"    - name: {yaml_string(model)}",
			"      provider: openAI",
			"      params:",
			'        apiKey: "$OPENAI_API_KEY"',
			"      transformation:",
			'        model: llmRequest.model.stripPrefix("openai/")',
			"      authorization:",
			"        rules:",
		]
		entry.extend(
			"          - " + yaml_string(f'"{role}" in jwt.realm_access.roles')
			for role in sorted(roles)
		)
		model_entries.append("\n".join(entry))

	template = TEMPLATE.read_text(encoding="utf-8")
	if template.count(MARKER_MODELS) != 1 or template.count(MARKER_TOOLS) != 1:
		raise ValueError("Gateway template must contain each agent policy marker exactly once.")
	return (
		template.replace(MARKER_MODELS, "\n".join(model_entries))
		.replace(MARKER_TOOLS, "      rules:\n" + "\n".join(tool_rules))
	)


def main() -> None:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--check", action="store_true", help="Validate identities without writing output.")
	parser.add_argument("--identity", help="Select an agent identity.")
	parser.add_argument("--print-default-model", action="store_true", help="Print the selected agent's default model.")
	args = parser.parse_args()
	agents, _ = load_config()
	if args.print_default_model:
		if not args.identity:
			parser.error("--print-default-model requires --identity.")
		agent = next((item for item in agents if item["id"] == args.identity), None)
		if agent is None:
			parser.error(f"Unknown agent identity: {args.identity}")
		print(agent["default_model"])
		return
	if args.identity:
		parser.error("--identity is only valid with --print-default-model.")
	if args.check:
		print(f"Validated {len(agents)} agent identity files.")
		return
	OUTPUT.parent.mkdir(parents=True, exist_ok=True)
	OUTPUT.write_text(render(agents), encoding="utf-8")
	print(f"Generated gateway policy for {len(agents)} agents: {OUTPUT}")


if __name__ == "__main__":
	main()
