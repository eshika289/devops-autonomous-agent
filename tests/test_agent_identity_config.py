import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


GENERATOR_PATH = Path(__file__).resolve().parents[1] / "scripts" / "generate_agentgateway.py"
SPEC = importlib.util.spec_from_file_location("generate_agentgateway", GENERATOR_PATH)
if SPEC is None or SPEC.loader is None:
	raise RuntimeError("Could not load gateway config generator for tests.")
generator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(generator)


class AgentIdentityConfigTests(unittest.TestCase):
	def test_agent_files_generate_model_and_mcp_policies(self):
		agents, folders = generator.load_config()
		config = generator.render(agents)

		self.assertEqual(
			{agent["id"] for agent in agents},
			{"devops-agent-user", "ticket-triage-user"},
		)
		self.assertEqual(folders, ["APP-01"])
		self.assertIn('"agent-devops-user" in jwt.realm_access.roles', config)
		self.assertIn('"agent-triage-user" in jwt.realm_access.roles', config)
		self.assertIn('mcp.tool.target == "github"', config)
		self.assertIn('mcp.tool.name in ["getIssue"]', config)
		self.assertNotIn("# AGENT_", config)

	def test_default_model_is_selected_from_agent_definition(self):
		agents, _ = generator.load_config()
		agent = next(item for item in agents if item["id"] == "ticket-triage-user")

		self.assertEqual(agent["default_model"], "openai/gpt-4.1")
		self.assertIn(agent["default_model"], agent["models"])

	def test_jenkins_folder_roles_are_reserved(self):
		agent = {
			"id": "restricted-agent",
			"keycloak_username": "restricted-agent",
			"role": "jenkins-APP-01",
			"default_model": "openai/gpt-4o-mini",
			"models": ["openai/gpt-4o-mini"],
			"tools": {},
		}
		with tempfile.TemporaryDirectory() as temp_dir:
			identities_dir = Path(temp_dir)
			(identities_dir / "restricted-agent.json").write_text(json.dumps(agent))
			(identities_dir / "jenkins_folder_allowlist.json").write_text(
				json.dumps({"allowed_jenkins_folders": ["APP-01"]})
			)
			with patch.object(generator, "IDENTITIES_DIR", identities_dir):
				with self.assertRaisesRegex(ValueError, "invalid Keycloak role"):
					generator.load_config()


if __name__ == "__main__":
	unittest.main()
