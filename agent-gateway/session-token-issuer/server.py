"""mTLS-authenticated issuer for app-scoped Keycloak access tokens."""

import json
import os
import re
import secrets
import ssl
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlencode

import requests

REALM = "devops-agent"
CLIENT_ID = "agentgateway"
KEYCLOAK_URL = os.environ.get("KEYCLOAK_URL", "http://keycloak:8080").rstrip("/")
AGENTS_DIR = os.environ.get(
	"AGENT_IDENTITIES_DIR", "/etc/session-token-issuer/agent_identities"
)
APP_FOLDER_PATTERN = re.compile(r"^APP-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
TOKEN_LIFETIME_SECONDS = 300
REQUEST_TIMEOUT = (5, 15)
CLIENT_ATTRIBUTE_MAPPERS = (
	{
		"name": "agent-id-claim",
		"protocol": "openid-connect",
		"protocolMapper": "oidc-usermodel-attribute-mapper",
		"config": {
			"user.attribute": "agent_id",
			"claim.name": "agent_id",
			"jsonType.label": "String",
			"access.token.claim": "true",
			"id.token.claim": "false",
			"userinfo.token.claim": "false",
		},
	},
	{
		"name": "ticket-key-claim",
		"protocol": "openid-connect",
		"protocolMapper": "oidc-usermodel-attribute-mapper",
		"config": {
			"user.attribute": "ticket_key",
			"claim.name": "ticket_key",
			"jsonType.label": "String",
			"access.token.claim": "true",
			"id.token.claim": "false",
			"userinfo.token.claim": "false",
		},
	},
	{
		"name": "jenkins-folders-claim",
		"protocol": "openid-connect",
		"protocolMapper": "oidc-usermodel-attribute-mapper",
		"config": {
			"user.attribute": "jenkins_folders",
			"claim.name": "jenkins_folders",
			"jsonType.label": "String",
			"multivalued": "true",
			"access.token.claim": "true",
			"id.token.claim": "false",
			"userinfo.token.claim": "false",
		},
	},
)


class IssuanceError(RuntimeError):
	"""Raised when a session token cannot be safely issued."""


def _read_config() -> dict:
	agents = {}
	for path in sorted(os.scandir(AGENTS_DIR), key=lambda entry: entry.name):
		if not path.is_file() or not path.name.endswith(".json") or path.name == "jenkins_folder_allowlist.json":
			continue
		with open(path.path, encoding="utf-8") as file:
			agent = json.load(file)
		if (
			not isinstance(agent, dict)
			or not isinstance(agent.get("id"), str)
			or path.name != f"{agent['id']}.json"
			or not isinstance(agent.get("keycloak_username"), str)
			or not isinstance(agent.get("role"), str)
		):
			raise ValueError(f"Invalid agent identity file: {path.name}.")
		agents[agent["id"]] = agent
	with open(
		os.path.join(AGENTS_DIR, "jenkins_folder_allowlist.json"),
		encoding="utf-8",
	) as file:
		policy = json.load(file)
	if not isinstance(policy, dict):
		raise ValueError("Jenkins folder policy must be a JSON object.")
	return {
		"agents": agents,
		"allowed_jenkins_folders": policy.get("allowed_jenkins_folders"),
	}


def _json_request(
	method: str,
	url: str,
	*,
	payload: object | None = None,
	token: str | None = None,
) -> tuple[int, object | None]:
	headers = {"Accept": "application/json"}
	if token:
		headers["Authorization"] = f"Bearer {token}"
	response = requests.request(
		method,
		url,
		json=payload,
		headers=headers,
		timeout=REQUEST_TIMEOUT,
	)
	if not response.content:
		return response.status_code, None
	try:
		return response.status_code, response.json()
	except requests.exceptions.JSONDecodeError as error:
		raise IssuanceError("Keycloak returned an invalid JSON response.") from error


def _admin_access_token() -> str:
	username = os.environ.get("KEYCLOAK_ADMIN_USERNAME", "admin")
	password = os.environ.get("KEYCLOAK_ADMIN_PASSWORD")
	if not password:
		raise IssuanceError("Keycloak admin password is not configured.")
	deadline = time.monotonic() + 60
	while True:
		try:
			response = requests.post(
				f"{KEYCLOAK_URL}/realms/master/protocol/openid-connect/token",
				data={
					"grant_type": "password",
					"client_id": "admin-cli",
					"username": username,
					"password": password,
				},
				timeout=REQUEST_TIMEOUT,
			)
			break
		except requests.RequestException as error:
			if time.monotonic() >= deadline:
				raise IssuanceError("Keycloak did not become reachable.") from error
			time.sleep(2)
	if response.status_code != 200:
		raise IssuanceError("Keycloak admin authentication failed.")
	data = response.json()
	token = data.get("access_token") if isinstance(data, dict) else None
	if not isinstance(token, str) or not token:
		raise IssuanceError("Keycloak returned no admin token.")
	return token


def _role(admin_token: str, role_name: str) -> dict:
	status, role = _json_request(
		"GET",
		f"{KEYCLOAK_URL}/admin/realms/{REALM}/roles/{quote(role_name, safe='')}",
		token=admin_token,
	)
	if status == 404:
		status, _ = _json_request(
			"POST",
			f"{KEYCLOAK_URL}/admin/realms/{REALM}/roles",
			payload={"name": role_name},
			token=admin_token,
		)
		if status not in (201, 409):
			raise IssuanceError(f"Could not create Keycloak role {role_name!r}.")
		status, role = _json_request(
			"GET",
			f"{KEYCLOAK_URL}/admin/realms/{REALM}/roles/{quote(role_name, safe='')}",
			token=admin_token,
		)
	if status != 200 or not isinstance(role, dict) or not role.get("id"):
		raise IssuanceError(f"Required Keycloak role {role_name!r} is missing.")
	return role


def _find_user(admin_token: str, username: str) -> dict | None:
	status, users = _json_request(
		"GET",
		f"{KEYCLOAK_URL}/admin/realms/{REALM}/users?"
		+ urlencode({"username": username, "exact": "true"}),
		token=admin_token,
	)
	if status != 200 or not isinstance(users, list):
		raise IssuanceError("Could not inspect Keycloak users.")
	return next(
		(
			user
			for user in users
			if isinstance(user, dict) and user.get("username") == username
		),
		None,
	)


def validate_app_id(app_id: object, allowlist: object) -> str | None:
	if app_id in (None, ""):
		return None
	if (
		not isinstance(app_id, str)
		or not APP_FOLDER_PATTERN.fullmatch(app_id)
		or not isinstance(allowlist, list)
		or app_id not in allowlist
	):
		raise IssuanceError("The requested app ID is not allowlisted.")
	return app_id


def _ensure_named_agents() -> None:
	config = _read_config()
	agents = config.get("agents")
	folders = config.get("allowed_jenkins_folders")
	if not isinstance(agents, dict) or not isinstance(folders, list):
		raise IssuanceError("Agent identities and Jenkins folders must be configured.")
	admin_token = _admin_access_token()
	profile_url = f"{KEYCLOAK_URL}/admin/realms/{REALM}/users/profile"
	status, profile = _json_request("GET", profile_url, token=admin_token)
	if status != 200 or not isinstance(profile, dict):
		raise IssuanceError("Could not inspect the Keycloak user profile.")
	profile_attributes = profile.get("attributes")
	if not isinstance(profile_attributes, list):
		raise IssuanceError("Keycloak returned an invalid user profile.")
	profile_changed = False
	for attribute_name, display_name, multivalued in (
		("agent_id", "Agent ID", False),
		("ticket_key", "Ticket key", False),
		("jenkins_folders", "Jenkins folders", True),
	):
		attribute = next(
			(
				item
				for item in profile_attributes
				if isinstance(item, dict) and item.get("name") == attribute_name
			),
			None,
		)
		if attribute is None:
			attribute = {"name": attribute_name, "displayName": display_name}
			profile_attributes.append(attribute)
			profile_changed = True
		if attribute.get("permissions") != {
			"view": ["admin"],
			"edit": ["admin"],
		}:
			attribute["permissions"] = {
				"view": ["admin"],
				"edit": ["admin"],
			}
			profile_changed = True
		if attribute.get("multivalued", False) != multivalued:
			attribute["multivalued"] = multivalued
			profile_changed = True
	if profile_changed:
		status, _ = _json_request(
			"PUT", profile_url, payload=profile, token=admin_token
		)
		if status not in (200, 204):
			raise IssuanceError("Could not configure Keycloak session attributes.")
	status, clients = _json_request(
		"GET",
		f"{KEYCLOAK_URL}/admin/realms/{REALM}/clients?"
		+ urlencode({"clientId": CLIENT_ID}),
		token=admin_token,
	)
	client = next(
		(
			entry
			for entry in clients
			if isinstance(entry, dict) and entry.get("clientId") == CLIENT_ID
		),
		None,
	) if status == 200 and isinstance(clients, list) else None
	if not isinstance(client, dict) or not isinstance(client.get("id"), str):
		raise IssuanceError(f"Could not find Keycloak client {CLIENT_ID!r}.")
	mapper_url = (
		f"{KEYCLOAK_URL}/admin/realms/{REALM}/clients/"
		f"{quote(client['id'], safe='')}/protocol-mappers/models"
	)
	status, mappers = _json_request("GET", mapper_url, token=admin_token)
	if status != 200 or not isinstance(mappers, list):
		raise IssuanceError("Could not inspect Keycloak client claim mappers.")
	mapper_names = {
		mapper.get("name")
		for mapper in mappers
		if isinstance(mapper, dict) and isinstance(mapper.get("name"), str)
	}
	for mapper in CLIENT_ATTRIBUTE_MAPPERS:
		if mapper["name"] in mapper_names:
			continue
		status, _ = _json_request(
			"POST", mapper_url, payload=mapper, token=admin_token
		)
		if status not in (201, 409):
			raise IssuanceError(
				f"Could not create Keycloak claim mapper {mapper['name']!r}."
			)
	status, realm = _json_request(
		"GET", f"{KEYCLOAK_URL}/admin/realms/{REALM}", token=admin_token
	)
	if status != 200 or not isinstance(realm, dict):
		raise IssuanceError("Could not inspect the Keycloak realm.")
	if realm.get("accessTokenLifespan") != TOKEN_LIFETIME_SECONDS:
		realm["accessTokenLifespan"] = TOKEN_LIFETIME_SECONDS
		status, _ = _json_request(
			"PUT",
			f"{KEYCLOAK_URL}/admin/realms/{REALM}",
			payload=realm,
			token=admin_token,
		)
		if status not in (200, 204):
			raise IssuanceError("Could not set the session token lifetime.")
	for folder in folders:
		if not isinstance(folder, str) or not APP_FOLDER_PATTERN.fullmatch(folder):
			raise IssuanceError(f"Invalid configured Jenkins folder {folder!r}.")
		_role(admin_token, f"jenkins-{folder}")
	seen_common_names = set()
	for agent_id, agent in agents.items():
		if not isinstance(agent_id, str) or not isinstance(agent, dict):
			raise IssuanceError("Invalid agent identity configuration.")
		username = agent.get("keycloak_username")
		role_name = agent.get("role")
		common_name = agent_id
		if not all(isinstance(value, str) and value for value in (username, role_name, common_name)):
			raise IssuanceError(f"Invalid configuration for agent {agent_id!r}.")
		if common_name in seen_common_names:
			raise IssuanceError("Workload certificate common names must be unique.")
		seen_common_names.add(common_name)
		role = _role(admin_token, role_name)
		user = _find_user(admin_token, username)
		if user is None:
			status, _ = _json_request(
				"POST",
				f"{KEYCLOAK_URL}/admin/realms/{REALM}/users",
				payload={
					"username": username,
					"enabled": True,
					"emailVerified": True,
					"attributes": {"agent_id": [agent_id]},
				},
				token=admin_token,
			)
			if status not in (201, 409):
				raise IssuanceError(f"Could not create named agent {agent_id!r}.")
			user = _find_user(admin_token, username)
		if not isinstance(user, dict) or not isinstance(user.get("id"), str):
			raise IssuanceError(f"Could not find named agent {agent_id!r}.")
		role_url = (
			f"{KEYCLOAK_URL}/admin/realms/{REALM}/users/"
			f"{quote(user['id'], safe='')}/role-mappings/realm"
		)
		status, current_roles = _json_request("GET", role_url, token=admin_token)
		if status != 200 or not isinstance(current_roles, list):
			raise IssuanceError(f"Could not inspect roles for agent {agent_id!r}.")
		if not any(
			isinstance(item, dict) and item.get("name") == role_name
			for item in current_roles
		):
			status, _ = _json_request(
				"POST", role_url, payload=[role], token=admin_token
			)
			if status not in (200, 204):
				raise IssuanceError(f"Could not assign role for agent {agent_id!r}.")


def _issue_session_token(agent: dict, issue_key: str, app_id: object = None) -> str:
	if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*-[0-9]+", issue_key):
		raise IssuanceError("Invalid Jira issue key.")

	config = _read_config()
	allowed_folders = config.get("allowed_jenkins_folders")
	if not isinstance(allowed_folders, list):
		raise IssuanceError("The Jenkins folder allowlist is not configured.")
	validated_app_id = validate_app_id(app_id, allowed_folders)
	folder_roles = [f"jenkins-{validated_app_id}"] if validated_app_id else []

	admin_token = _admin_access_token()
	base_role = agent.get("role")
	if not isinstance(base_role, str) or not base_role:
		raise IssuanceError("The configured agent has no Keycloak role.")
	role_names = [base_role, *folder_roles]
	roles = [_role(admin_token, role_name) for role_name in role_names]

	session_id = uuid.uuid4().hex
	username = f"session-{session_id}"
	status, _ = _json_request(
		"POST",
		f"{KEYCLOAK_URL}/admin/realms/{REALM}/users",
		payload={
			"username": username,
			# Keycloak 26 enables Verify Profile for new realms. Give disposable
			# users a complete synthetic profile so a password grant does not
			# require an interactive profile update.
			"firstName": "Ticket",
			"lastName": "Session",
			"email": f"{username}@example.invalid",
			"enabled": True,
			"emailVerified": True,
			# Session users authenticate immediately through a non-interactive
			# password grant, so realm default actions (for example, profile or
			# password setup) must not block token issuance.
			"requiredActions": [],
			"attributes": {
				"agent_id": [agent["id"]],
				"ticket_key": [issue_key],
			"jenkins_folders": [validated_app_id] if validated_app_id else [],
			},
		},
		token=admin_token,
	)
	if status != 201:
		raise IssuanceError(f"Could not create session identity (HTTP {status}).")
	user_id = None
	try:
		status, users = _json_request(
			"GET",
			f"{KEYCLOAK_URL}/admin/realms/{REALM}/users?"
			+ urlencode({"username": username, "exact": "true"}),
			token=admin_token,
		)
		if status != 200 or not isinstance(users, list) or not users:
			raise IssuanceError("Could not locate the new session identity.")
		user_id = users[0].get("id")
		if not isinstance(user_id, str) or not user_id:
			raise IssuanceError("Keycloak returned an invalid session identity.")
		user_url = f"{KEYCLOAK_URL}/admin/realms/{REALM}/users/{quote(user_id, safe='')}"
		status, _ = _json_request(
			"POST",
			user_url + "/role-mappings/realm",
			payload=roles,
			token=admin_token,
		)
		if status not in (200, 204):
			raise IssuanceError("Could not assign session permissions.")
		password = secrets.token_urlsafe(48)
		status, _ = _json_request(
			"PUT",
			user_url + "/reset-password",
			payload={"type": "password", "value": password, "temporary": False},
			token=admin_token,
		)
		if status not in (200, 204):
			raise IssuanceError("Could not set the session credential.")
		response = requests.post(
			f"{KEYCLOAK_URL}/realms/{REALM}/protocol/openid-connect/token",
			data={
				"grant_type": "password",
				"client_id": CLIENT_ID,
				"scope": "openid",
				"username": username,
				"password": password,
			},
			timeout=REQUEST_TIMEOUT,
		)
		if response.status_code != 200:
			raise IssuanceError("Keycloak rejected the session token request.")
		token_data = response.json()
		access_token = token_data.get("access_token")
		if not isinstance(access_token, str) or not access_token:
			raise IssuanceError("Keycloak returned no session access token.")
		return access_token
	finally:
		if user_id is None:
			user = _find_user(admin_token, username)
			user_id = user.get("id") if isinstance(user, dict) else None
		if isinstance(user_id, str) and user_id:
			user_url = f"{KEYCLOAK_URL}/admin/realms/{REALM}/users/{quote(user_id, safe='')}"
			status, _ = _json_request("DELETE", user_url, token=admin_token)
			if status not in (200, 204):
				raise IssuanceError("Could not remove the temporary Keycloak identity.")


class Handler(BaseHTTPRequestHandler):
	server_version = "SessionTokenIssuer/1.0"

	def do_POST(self) -> None:
		if self.path != "/session-token":
			self.send_error(404)
			return
		certificate = self.connection.getpeercert()
		common_name = next(
			(
				value
				for rdn in certificate.get("subject", ())
				for key, value in rdn
				if key == "commonName"
			),
			None,
		)
		config = _read_config()
		agents = config.get("agents")
		agent = next(
			(
				entry
				for agent_id, entry in agents.items()
				if isinstance(entry, dict)
				and agent_id == common_name
			),
			None,
		) if isinstance(agents, dict) else None
		if agent is None:
			self._respond(403, b"Workload certificate is not mapped to an agent.")
			return
		try:
			length = int(self.headers.get("Content-Length", "0"))
			if length <= 0 or length > 4096:
				raise IssuanceError("Invalid request body size.")
			payload = json.loads(self.rfile.read(length))
			issue_key = payload.get("issue_key") if isinstance(payload, dict) else None
			app_id = payload.get("app_id") if isinstance(payload, dict) else None
			if not isinstance(issue_key, str):
				raise IssuanceError("issue_key is required.")
			token = _issue_session_token(agent, issue_key, app_id)
		except (
			IssuanceError,
			requests.RequestException,
			ValueError,
			KeyError,
		) as error:
			self._respond(400, str(error).encode("utf-8"))
			return
		self._respond(200, token.encode("ascii"))

	def _respond(self, status: int, body: bytes) -> None:
		self.send_response(status)
		self.send_header("Content-Type", "text/plain; charset=utf-8")
		self.send_header("Cache-Control", "no-store")
		self.send_header("Content-Length", str(len(body)))
		self.end_headers()
		self.wfile.write(body)

	def log_message(self, format: str, *args: object) -> None:
		print(f"session-token-issuer: {format % args}")


def main() -> None:
	_ensure_named_agents()
	server = ThreadingHTTPServer(("0.0.0.0", 9443), Handler)
	context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
	context.minimum_version = ssl.TLSVersion.TLSv1_2
	context.load_cert_chain(
		"/run/secrets/tls/server.crt",
		"/run/secrets/tls/server.key",
	)
	context.load_verify_locations(cafile="/run/secrets/tls/ca.crt")
	context.verify_mode = ssl.CERT_REQUIRED
	server.socket = context.wrap_socket(server.socket, server_side=True)
	server.serve_forever()


if __name__ == "__main__":
	main()
