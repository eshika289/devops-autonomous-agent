# MCP gateway development stack

The local stack uses Agentgateway as a virtual MCP server in front of the
Jenkins, Jira, GitHub, and AWS MCP servers. It exposes an MCP endpoint at
`http://localhost:3000/mcp` and an authenticated OpenAI-compatible endpoint at
`http://localhost:4000/v1`. Keycloak issues access tokens; Agentgateway
validates them and enforces the policies generated from
`agent_identities/*.json`.

This is a development setup only. Keycloak uses HTTP and a development
database, and its admin UI is bound to loopback. Do not expose these services
to an untrusted network or reuse development credentials in production.

## Start

Copy `.env.example` to `.env` if needed. Keep existing service credentials and
set the local Keycloak admin password and session key. Generate a session key:

```sh
openssl rand -hex 32
```

Set `KEYCLOAK_ADMIN_PASSWORD`, `MCP_SESSION_KEY`, Jira credentials, OpenAI and
GitHub API keys, and read-only AWS credentials in `agent-gateway/.env`. The
launcher uses the Jira credentials to read issue labels and resolve the app ID.
Set `AWS_SESSION_TOKEN` when using temporary credentials. Keep this file private.
Then run from the repository root:

```sh
bash scripts/run_ticket.sh OPS-123
```

The gateway proxies GitHub's hosted official MCP endpoint and the regional
AWS-managed MCP endpoint. Their credentials and AWS SigV4 signing stay on the
gateway side. The OpenAI API key is used by Agentgateway's model proxy and is
not available to the runtime.

LangSmith tracing is optional and disabled by default. To enable it, set
`LANGSMITH_API_KEY` in `agent-gateway/.env` and `LANGSMITH_TRACING=true` in
`agent-runtime/.env`. Traces go through the OpenTelemetry Collector; the
LangSmith key is only available to that collector. For non-US regions, set
`LANGSMITH_ENDPOINT` in the gateway `.env`.

## Agent identities and policy

Named agent identities and their baseline Keycloak roles are defined in
`agent_identities/*.json`. Each file is the source of truth for one agent's
identity, Keycloak username and role, allowed tools, model allowlist, and
default model. `scripts/generate_agentgateway.py` validates these files and
generates the gateway configuration under the ignored `.local/generated/`
directory before startup. The session token issuer supports every configured
agent identity, using the request's mTLS certificate to select its baseline role.
The realm import contains only shared client and claim configuration.

To add an agent, copy an existing JSON file in `agent_identities/`, give it a
matching filename and unique `id`, `keycloak_username`, and `role`, then list
its tools, models, and `default_model`. Set `AGENT_RUNTIME_IDENTITY` to the
agent's `id` in `agent-runtime/.env`; the launcher uses that identity's model
automatically, and the mTLS certificate common name is derived from that ID.
Tool names are validated and generated into the gateway policy automatically.

The `allowed_jenkins_folders` list in
`agent_identities/jenkins_folder_allowlist.json` is an explicit
allowlist. The launcher reads each issue's Jira labels and selects at most one
exact, allowlisted app ID beginning with `APP-`. It passes that app ID to the
session token issuer, which grants the matching Jenkins role. Missing,
malformed, or unregistered labels grant no Jenkins access; the agent can still
use its other authorized tools. Agentgateway hides Jenkins tools when no
folder role is present and checks the requested top-level folder again on every
call.

Every ticket gets a unique, temporary Keycloak session user with the named
agent's baseline role and only that ticket's approved folder roles. The token
expires after five minutes, and the temporary user is removed after issuance,
avoiding shared-user role races between concurrent tickets. A token also
carries the requested ticket key; gateway guardrails reject Jira reads,
comments, or transitions targeting any other issue.

## mTLS workload identity

The launcher creates a one-run client certificate signed by a local private
CA, then uses it to request a ticket- and app-scoped token from the session
token issuer over mTLS. The runtime receives only the short-lived token file as
a read-only mount; the token is not an environment variable. The local CA files are
generated under ignored `agent-gateway/.local/pki/`. Never commit or distribute
the CA private key. The launcher deletes its per-run certificate, key, and
token file when finished.

For production, replace the local CA workflow with SPIFFE/SPIRE or the
platform's native workload identity. Do not change the issuer to trust
unverified certificate subjects or arbitrary client-requested app IDs.

## Connect clients

Configure other MCP clients with `http://localhost:3000/mcp` and a short-lived
Keycloak access token. The autonomous runtime uses one authenticated gateway
catalog and groups the Jira, Jenkins, GitHub, and AWS tools by name. Keep the
Jenkins MCP service private to the Compose network.

## Useful capabilities

- MCP federation behind one authenticated endpoint.
- CEL authorization by agent role, target, tool, and model.
- Jenkins argument guardrails and server-side path validation.
- OpenTelemetry forwarding to LangSmith without exposing the LangSmith API key
  to the runtime.
- Request logs and metrics; avoid logging tool arguments or results that may
  contain secrets or ticket data.

Agentgateway's native MCP authorization uses CEL, not Cedar. Ordinary
`mcpAuthorization` rules cannot inspect tool arguments, so argument-level
restrictions use `mcpGuardrails`.
