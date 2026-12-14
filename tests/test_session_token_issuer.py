import importlib.util
import threading
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch


ISSUER_PATH = (
	Path(__file__).resolve().parents[1]
	/ "agent-gateway"
	/ "session-token-issuer"
	/ "server.py"
)
SPEC = importlib.util.spec_from_file_location("session_token_issuer", ISSUER_PATH)
if SPEC is None or SPEC.loader is None:
	raise RuntimeError("Could not load session token issuer module for tests.")
issuer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(issuer)


class SessionTokenIssuerTests(unittest.TestCase):
	def test_issuer_loads_per_agent_files_and_folder_allowlist(self):
		identities_dir = (
			Path(__file__).resolve().parents[1]
			/ "agent-gateway"
			/ "agent_identities"
		)
		with patch.object(issuer, "AGENTS_DIR", str(identities_dir)):
			config = issuer._read_config()

		self.assertEqual(
			set(config["agents"]),
			{"devops-agent-user", "ticket-triage-user"},
		)
		self.assertEqual(config["agents"]["devops-agent-user"]["role"], "agent-devops-user")
		self.assertEqual(config["allowed_jenkins_folders"], ["APP-01"])

	def test_app_id_must_be_allowlisted_and_well_formed(self):
		self.assertEqual(issuer.validate_app_id("APP-01", ["APP-01"]), "APP-01")
		self.assertIsNone(issuer.validate_app_id("", ["APP-01"]))
		self.assertIsNone(issuer.validate_app_id(None, ["APP-01"]))
		for app_id in ("APP-02", "APP-../x", 1):
			with self.subTest(app_id=app_id), self.assertRaises(issuer.IssuanceError):
				issuer.validate_app_id(app_id, ["APP-01"])

	def test_each_ticket_gets_a_unique_keycloak_user_and_only_its_roles(self):
		created_users = []
		user_tickets = {}
		role_assignments = {}
		deleted_users = []
		lock = threading.Lock()

		def admin_request(method, url, *, payload=None, token=None):
			if method == "GET" and "/roles/" in url:
				role_name = url.rsplit("/", 1)[-1]
				return 200, {"id": f"id-{role_name}", "name": role_name}
			if method == "POST" and url.endswith("/users"):
				with lock:
					username = payload["username"]
					created_users.append(username)
					user_tickets[username] = payload["attributes"]["ticket_key"][0]
				return 201, None
			if method == "GET" and "/users?" in url:
				username = parse_qs(urlsplit(url).query)["username"][0]
				return 200, [{"id": f"id-{username}"}]
			if method == "POST" and "/role-mappings/realm" in url:
				user_id = url.split("/users/", 1)[1].split("/", 1)[0]
				with lock:
					role_assignments[user_id] = [role["name"] for role in payload]
				return 204, None
			if method == "PUT" and url.endswith("/reset-password"):
				return 204, None
			if method == "DELETE":
				with lock:
					deleted_users.append(url.rsplit("/", 1)[-1])
				return 204, None
			raise AssertionError((method, url))

		token_response = SimpleNamespace(
			status_code=200,
			json=lambda: {"access_token": "session-token"},
		)
		agent = {
			"id": "devops-agent-user",
			"role": "agent-devops-user",
		}
		with (
			patch.object(issuer, "_read_config", return_value={"allowed_jenkins_folders": ["APP-01", "APP-02"]}),
			patch.object(issuer, "_admin_access_token", return_value="admin-token"),
			patch.object(issuer, "_json_request", side_effect=admin_request),
			patch.object(issuer.requests, "post", return_value=token_response),
		):
			with ThreadPoolExecutor(max_workers=2) as executor:
				tokens = list(
					executor.map(
						lambda args: issuer._issue_session_token(agent, *args),
						[("OPS-123", "APP-01"), ("OPS-124", "APP-02")],
					)
				)

		self.assertEqual(tokens, ["session-token", "session-token"])
		self.assertEqual(len(created_users), 2)
		self.assertNotEqual(created_users[0], created_users[1])
		self.assertEqual(
			role_assignments[
				f"id-{next(user for user in created_users if user_tickets[user] == 'OPS-123')}"
			],
			["agent-devops-user", "jenkins-APP-01"],
		)
		self.assertEqual(
			role_assignments[
				f"id-{next(user for user in created_users if user_tickets[user] == 'OPS-124')}"
			],
			["agent-devops-user", "jenkins-APP-02"],
		)
		self.assertCountEqual(deleted_users, [f"id-{user}" for user in created_users])

	def test_missing_app_id_gets_only_agent_role(self):
		role_assignments = []

		def admin_request(method, url, *, payload=None, token=None):
			if method == "GET" and "/roles/" in url:
				role_name = url.rsplit("/", 1)[-1]
				return 200, {"id": f"id-{role_name}", "name": role_name}
			if method == "POST" and url.endswith("/users"):
				return 201, None
			if method == "GET" and "/users?" in url:
				return 200, [{"id": "session-id"}]
			if method == "POST" and "/role-mappings/realm" in url:
				role_assignments.append([role["name"] for role in payload])
				return 204, None
			if method in {"PUT", "DELETE"}:
				return 204, None
			raise AssertionError((method, url))

		token_response = SimpleNamespace(
			status_code=200,
			json=lambda: {"access_token": "session-token"},
		)
		with (
			patch.object(issuer, "_read_config", return_value={"allowed_jenkins_folders": ["APP-01"]}),
			patch.object(issuer, "_admin_access_token", return_value="admin-token"),
			patch.object(issuer, "_json_request", side_effect=admin_request),
			patch.object(issuer.requests, "post", return_value=token_response),
		):
			issuer._issue_session_token(
				{"id": "devops-agent-user", "role": "agent-devops-user"},
				"OPS-123",
				None,
			)

		self.assertEqual(role_assignments, [["agent-devops-user"]])


if __name__ == "__main__":
	unittest.main()
