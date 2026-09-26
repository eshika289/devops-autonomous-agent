# Token issuer API

This service exposes policy and bearer-token APIs backed by SQLite. The database
is stored in the persistent Compose volume `token-issuer-data` at
`/data/authorization.db`.

Set `TOKEN_ISSUER_ADMIN_TOKEN` in `mcp_servers/.env` to a random secret before
starting the service. For example, generate one with `openssl rand -hex 32`.
The ignored local `.env` file can be created from the example and edited:

```sh
cp mcp_servers/.env.example mcp_servers/.env
openssl rand -hex 32
```

Paste the generated value into `TOKEN_ISSUER_ADMIN_TOKEN` in that `.env` file,
then start/restart the issuer with
`docker compose -f mcp_servers/docker-compose.yml up -d --build token-issuer`.
The API is published only on `127.0.0.1:8001` by default. Policy and token
creation returns HTTP 503 until the admin token is configured.

## APIs

Admin endpoints require `Authorization: Bearer $TOKEN_ISSUER_ADMIN_TOKEN`.

Create a policy:

```http
POST /v1/policies
Authorization: Bearer <issuer-admin-token>
Content-Type: application/json

{"policy_name":"APP-01-read","folders":["APP-01"],"tools":["getJobsInFolder","getFolders"]}
```

Create a bearer token for a policy:

```http
POST /v1/tokens
Authorization: Bearer <issuer-admin-token>
Content-Type: application/json

{"policy_id":1,"expires_in_days":90}
```

The create-token response includes a random bearer token once. Store that secret
in the agent's approved secret store; the database stores only its SHA-256 hash.
`token_id` is a non-secret identifier. Tokens support expiration and the schema
has a `revoked_at` field for revocation.

Resolve the policy for a bearer token:

```http
GET /v1/policy
Authorization: Bearer <agent-token>
```

The response contains the token's policy ID/name, assigned folders and tools,
and expiry. `/healthz` is unauthenticated and returns service status.

Folder IDs must match `APP-NN` (for example `APP-01`); tool names must be
registered Jenkins MCP tools. The database schema and tool catalog are
initialized automatically at service startup.

The Jenkins MCP server resolves the bearer token through `/v1/policy` on every
tool call, checks that the tool is assigned, and requires `folder_path` or
`job_path` to begin with an assigned folder as its first segment. The issuer is
bound to localhost for local administration; use TLS, strong admin credential
management, and network controls before exposing it beyond the local machine.