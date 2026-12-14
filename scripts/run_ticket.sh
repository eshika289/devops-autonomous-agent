#!/usr/bin/env bash
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"
RUNTIME_ENV_FILE="$REPO_ROOT/agent-runtime/.env"
GATEWAY_ENV_FILE="$REPO_ROOT/agent-gateway/.env"
COMPOSE_FILE="$REPO_ROOT/agent-gateway/docker-compose.yml"

if [[ $# -ne 1 ]]; then
	printf 'Usage: %s <JIRA-ISSUE-KEY>\n' "$0" >&2
	exit 2
fi

ISSUE_KEY="$1"
if [[ ! "$ISSUE_KEY" =~ ^[A-Za-z][A-Za-z0-9_]*-[0-9]+$ ]]; then
	printf 'Error: issue key must look like OPS-123.\n' >&2
	exit 2
fi

if [[ ! -f "$RUNTIME_ENV_FILE" ]]; then
	printf 'Error: %s not found. Copy .env.example to .env and configure it first.\n' \
		"$RUNTIME_ENV_FILE" >&2
	exit 1
fi
if [[ ! -f "$GATEWAY_ENV_FILE" ]]; then
	printf 'Error: %s not found. Configure the local Keycloak admin and gateway environment first.\n' \
		"$GATEWAY_ENV_FILE" >&2
	exit 1
fi
if ! command -v docker >/dev/null 2>&1; then
	printf 'Error: Docker is required to start the gateway and runtime containers.\n' >&2
	exit 1
fi
for required_command in openssl curl python3; do
	if ! command -v "$required_command" >/dev/null 2>&1; then
		printf 'Error: %s is required to configure and run the ticket session.\n' "$required_command" >&2
		exit 1
	fi
done

printf 'This will run the agent on %s. It may transition the issue, comment on Jira,\n' \
	"$ISSUE_KEY"
printf 'and create a GitHub branch or pull request if the investigation warrants it.\n'
printf 'A disposable agent-runtime container will be created for this ticket and removed afterward.\n'
read -r -p "Continue? [y/N] " CONFIRMATION
if [[ ! "$CONFIRMATION" =~ ^[Yy]$ ]]; then
	printf 'Cancelled.\n'
	exit 1
fi

COMPOSE=(docker compose --env-file "$GATEWAY_ENV_FILE" --env-file "$RUNTIME_ENV_FILE" -f "$COMPOSE_FILE")

while IFS= read -r line || [[ -n "$line" ]]; do
	line="${line#export }"
	for secret_name in \
		LANGSMITH_API_KEY MCP_GATEWAY_TOKEN OPENAI_API_KEY JIRA_API_TOKEN \
		JENKINS_TOKEN \
		GITHUB_PERSONAL_ACCESS_TOKEN AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY \
		AWS_SESSION_TOKEN KEYCLOAK_ADMIN_PASSWORD; do
		if [[ "$line" == "$secret_name="* ]]; then
			printf 'Error: remove %s from agent-runtime/.env; keep secrets in agent-gateway/.env.\n' \
				"$secret_name" >&2
			exit 1
		fi
	done
done < "$RUNTIME_ENV_FILE"

set -a
source "$RUNTIME_ENV_FILE"
source "$GATEWAY_ENV_FILE"
set +a
AGENT_ID="${AGENT_RUNTIME_IDENTITY:-devops-agent-user}"
if [[ ! "$AGENT_ID" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]]; then
	printf 'Error: invalid AGENT_RUNTIME_IDENTITY.\n' >&2
	exit 2
fi
python3 "$SCRIPT_DIR/generate_agentgateway.py" --check
DEFAULT_MODEL="$(
	python3 "$SCRIPT_DIR/generate_agentgateway.py" \
		--identity "$AGENT_ID" --print-default-model
)"
python3 "$SCRIPT_DIR/generate_agentgateway.py"
if [[ "${LANGSMITH_TRACING:-false}" == "true" ]]; then
	if [[ -z "${LANGSMITH_API_KEY:-}" ]]; then
		printf 'Error: set LANGSMITH_API_KEY in agent-gateway/.env when LangSmith tracing is enabled.\n' >&2
		exit 1
	fi
fi

APP_ID="$(python3 - "$ISSUE_KEY" "$GATEWAY_ENV_FILE" <<'PY'
import base64
import json
import os
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

issue_key, env_file = sys.argv[1:]
required = ("JIRA_CLOUD_ID", "JIRA_USEREMAIL", "JIRA_API_TOKEN")
missing = [name for name in required if not os.environ.get(name)]
if missing:
	raise SystemExit("Error: Jira credentials are missing from agent-gateway/.env.")

credentials = f"{os.environ['JIRA_USEREMAIL']}:{os.environ['JIRA_API_TOKEN']}"
authorization = base64.b64encode(credentials.encode()).decode()
url = (
	"https://api.atlassian.com/ex/jira/"
	+ os.environ["JIRA_CLOUD_ID"]
	+ f"/rest/api/3/issue/{issue_key}?fields=labels"
)
request = Request(url, headers={"Accept": "application/json", "Authorization": f"Basic {authorization}"})
try:
	with urlopen(request, timeout=30) as response:
		issue = json.load(response)
except HTTPError as error:
	raise SystemExit(f"Error: Jira label lookup failed with HTTP {error.code}.") from None
except URLError:
	raise SystemExit("Error: could not reach Jira to read issue labels.") from None

allowlist_path = os.path.join(
	os.path.dirname(env_file), "agent_identities", "jenkins_folder_allowlist.json"
)
with open(allowlist_path, encoding="utf-8") as file:
	allowlist = json.load(file).get("allowed_jenkins_folders", [])
fields = issue.get("fields")
labels = fields.get("labels", []) if isinstance(fields, dict) else None
if not isinstance(labels, list):
	raise SystemExit("Error: Jira returned an invalid issue labels list.")
matches = sorted({
	label
	for label in labels
	if isinstance(label, str)
	and re.fullmatch(r"APP-[A-Z0-9]+(?:-[A-Z0-9]+)*", label)
	and label in allowlist
})
if len(matches) > 1:
	raise SystemExit("Error: Jira issue has multiple allowlisted app ID labels; use one app ID per run.")
print(matches[0] if matches else "")
PY
)"

bash "$SCRIPT_DIR/ensure_gateway_pki.sh"
AGENTGATEWAY_UID="$(id -u)" AGENTGATEWAY_GID="$(id -g)" \
	"${COMPOSE[@]}" up -d --build jira-mcp agentgateway otel-collector session-token-issuer

SESSION_DIR="$(mktemp -d "${TMPDIR:-/tmp}/agent-runtime-session.XXXXXX")"
TOKEN_FILE="$SESSION_DIR/token"
cleanup() {
	rm -f \
		"$TOKEN_FILE" "$SESSION_DIR/client.key" "$SESSION_DIR/client.csr" \
		"$SESSION_DIR/client.crt" "$SESSION_DIR/client.ext"
	rmdir "$SESSION_DIR"
}
trap cleanup EXIT
: > "$TOKEN_FILE"
chmod 600 "$TOKEN_FILE"
openssl req -new -newkey rsa:2048 -nodes \
	-keyout "$SESSION_DIR/client.key" \
	-out "$SESSION_DIR/client.csr" \
	-subj "/CN=$AGENT_ID"
printf '%s\n' "extendedKeyUsage=clientAuth" > "$SESSION_DIR/client.ext"
openssl x509 -req \
	-in "$SESSION_DIR/client.csr" \
	-CA "$REPO_ROOT/agent-gateway/.local/pki/ca.crt" \
	-CAkey "$REPO_ROOT/agent-gateway/.local/pki/ca.key" \
	-set_serial "0x$(openssl rand -hex 16)" \
	-out "$SESSION_DIR/client.crt" \
	-days 1 \
	-sha256 \
	-extfile "$SESSION_DIR/client.ext" >/dev/null
chmod 600 "$SESSION_DIR/client.key"
if ! HTTP_STATUS="$(curl --silent --show-error \
	--connect-timeout 5 --max-time 30 \
	--retry 15 --retry-delay 2 --retry-all-errors \
	--cacert "$REPO_ROOT/agent-gateway/.local/pki/ca.crt" \
	--cert "$SESSION_DIR/client.crt" \
	--key "$SESSION_DIR/client.key" \
	-H "Content-Type: application/json" \
	--data "{\"issue_key\":\"$ISSUE_KEY\",\"app_id\":\"$APP_ID\"}" \
	--output "$TOKEN_FILE" --write-out '%{http_code}' \
	https://localhost:9443/session-token)"; then
	printf 'Error: could not complete the mTLS request to the session token issuer.\n' >&2
	exit 1
fi
if [[ "$HTTP_STATUS" != "200" ]]; then
	printf 'Error: session token issuer returned HTTP %s' "$HTTP_STATUS" >&2
	if [[ -s "$TOKEN_FILE" ]]; then
		printf ': %s' "$(<"$TOKEN_FILE")" >&2
	fi
	printf '\n' >&2
	exit 1
fi
if [[ ! -s "$TOKEN_FILE" ]]; then
	printf 'Error: session token issuer returned an empty session token.\n' >&2
	exit 1
fi
AGENTGATEWAY_UID="$(id -u)" AGENTGATEWAY_GID="$(id -g)" \
	"${COMPOSE[@]}" run --rm --build --no-deps \
	--volume "$TOKEN_FILE:/run/secrets/mcp_gateway_token:ro" \
	-e "OPENAI_MODEL=$DEFAULT_MODEL" \
	-e "AGENT_RUNTIME_IDENTITY=$AGENT_ID" \
	agent-runtime "$ISSUE_KEY"
