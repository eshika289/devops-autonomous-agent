# MCP gateway development stack

The local stack uses Agentgateway as a virtual MCP server in front of the Jenkins and Jira Streamable HTTP servers. It exposes one endpoint at `http://localhost:3000/mcp`. Keycloak issues JWTs; Agentgateway validates them and applies tool and Jenkins-folder policies from `gateway/agentgateway.yaml`.

This is a development setup only. Keycloak runs with HTTP and a development database, and its admin UI is bound to loopback. Do not expose these services to an untrusted network or reuse development credentials in production.

## Start

If `agent-gateway/.env` does not exist, create it from the example. If it already
exists, keep its current service credentials and add the Keycloak admin password
and session key settings shown in `.env.example`. Generate a session key with:

```sh
openssl rand -hex 32
```

Set `KEYCLOAK_ADMIN_PASSWORD` to a local admin password and `MCP_SESSION_KEY` to the generated 64-character hex value in `agent-gateway/.env`. Keep this file private. Then start the stack from the repository root:

```sh
docker compose --env-file agent-gateway/.env -f agent-gateway/docker-compose.yml up -d
```

The `devops-agent` realm and the `agentgateway` public client are imported on first startup. The client includes an audience mapper that adds `agentgateway` to access tokens.

## Create agent identities

Open the Keycloak admin console at `http://localhost:7080`, sign in with the bootstrap admin credentials, and select the `devops-agent` realm.

Create a separate enabled user for each agent identity. Set a password under **Credentials**, then assign realm roles under **Role mapping**:

- `ticket-worker` exposes Jira `getOpenStories`, `addComment`, and `moveStoryToInProgress`, plus the read-only Jenkins tools.
- `ticket-triage` exposes Jira `getOpenStories` and a smaller Jenkins read-only subset.
- Add `jenkins-APP-01` to grant access to Jenkins paths rooted at `APP-01`. Add corresponding `jenkins-<folder>` realm roles for other allowed top-level folders.

The agent needs both its workflow role and a folder role to use scoped Jenkins tools. Tool calls outside the role's allowlist are hidden from `tools/list` and rejected if called directly. Jenkins paths with empty, `.` or `..` segments or backslashes are rejected by a gateway guardrail and again by the Jenkins server's local path validation.

For local scripted runs, obtain a short-lived access token with Keycloak's development password grant (replace the values interactively; do not commit them):

```sh
curl -sS -X POST http://localhost:7080/realms/devops-agent/protocol/openid-connect/token \
  -d grant_type=password \
  -d client_id=agentgateway \
  -d scope=openid \
  -d username='<agent-user>' \
  -d password='<agent-password>' | jq -r .access_token
```

Send the resulting token as `Authorization: Bearer <access-token>` when connecting to `http://localhost:3000/mcp`. Use the separate user identity assigned to each agent, not a shared identity. Direct Access Grants are enabled only to make local development and tests easy; use an appropriate service identity flow for deployment.

## Connect clients

Configure the agent's MCP client with the single Streamable HTTP endpoint `http://localhost:3000/mcp` and a bearer token. The workspace `.vscode/mcp.json` prompts for the token. Tokens expire; obtain a fresh one from Keycloak when needed.

The autonomous agent keeps logical `jenkins` and `jira` tool groups, but both MCP connections now use the same authenticated gateway URL. Agentgateway currently uses `prefixMode: never`; the current Jenkins and Jira tool catalogs have distinct names.

## Current scope and next integration

This first gateway migration federates Jenkins and Jira, which are already HTTP MCP services in this Compose project. GitHub and AWS are still launched by the agent as local stdio processes, so they are not yet behind this endpoint. To federate those too, run them as separately managed MCP services reachable over Streamable HTTP, then add targets and explicit tool allowlists here. Do not mount the Docker socket into Agentgateway just to launch subprocess containers.

Keycloak is the JWT issuer; there is no separate token-issuer service. Jenkins authorization is performed at Agentgateway; keep the Jenkins MCP service private to the Compose network.

## Useful capabilities

- MCP federation: aggregate multiple HTTP MCP servers behind one endpoint, namespace or preserve tool names, and manage per-target backend credentials.
- CEL authorization: filter tools from discovery and reject direct calls by Keycloak role, tool name, and target.
- CEL guardrails: inspect tool arguments and results to reject unsafe paths or mask sensitive data.
- MCP target conditions: omit an entire target before contacting it based on authenticated claims.
- Resilience controls: configure connection/request timeouts, retries where appropriate, and SSE keep-alives for long-lived streams.
- Observability: structured request logs, MCP request metrics, and OpenTelemetry traces; avoid logging tool arguments or results if they may contain secrets or ticket data.
- Broader gateway features: TLS, CORS, rate limits, external authorization, HTTP/gRPC routing, and an LLM gateway if you later want centralized model routing.

Agentgateway's native MCP authorization uses CEL, not Cedar. It can also integrate with an external authorization service. In this setup, CEL is the simpler fit; ordinary `mcpAuthorization` rules cannot inspect tool arguments, so argument-level restrictions use `mcpGuardrails`.