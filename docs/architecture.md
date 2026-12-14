# Architecture and session isolation

The host launcher coordinates a one-ticket run. The agent runtime runs in a
disposable container and reaches Jira, Jenkins, GitHub, AWS, and the model
provider only through Agentgateway.

## Request and data flow

```mermaid
flowchart LR
    subgraph Host[Host]
        JiraAPI[Jira REST API: read issue labels]
        Launcher[scripts/run_ticket.sh]
        ClientCert[One-run mTLS client certificate]
        TokenFile[0600 token file, mounted read-only]
        GatewayEnv[Gateway credentials in agent-gateway/.env]
    end

    subgraph Compose[Private Docker Compose network]
        Issuer[Session token issuer]
        Keycloak[Keycloak identity provider]
        Runtime[Disposable agent-runtime container]
        Gateway[Agentgateway: MCP + LLM proxy]
        JiraMCP[Jira MCP]
        JenkinsMCP[Jenkins MCP]
        GitHubMCP[GitHub hosted MCP]
        AWSMCP[AWS managed MCP]
        Collector[OpenTelemetry Collector]
    end

    OpenAI[OpenAI model provider]
    LangSmith[LangSmith]
    Logs[Container stdout/stderr and gateway request logs/metrics]

    JiraAPI -->|allowlisted app label| Launcher
    Launcher -->|issue key + app ID over mTLS| Issuer
    ClientCert -. authenticates launcher request .-> Issuer
    Issuer -->|admin API: create scoped session user| Keycloak
    Keycloak -->|five-minute JWT| Issuer
    Issuer -->|token response| Launcher
    Launcher -->|write token| TokenFile
    TokenFile -->|read-only bind mount| Runtime

    Runtime -->|Bearer JWT: getIssue and ticket actions| Gateway
    Runtime -->|Bearer JWT: model requests| Gateway
    Gateway -->|JWKS validation and role policy| Keycloak
    Gateway --> JiraMCP
    Gateway --> JenkinsMCP
    Gateway --> GitHubMCP
    Gateway --> AWSMCP
    Gateway -->|model proxy using gateway-held API key| OpenAI
    GatewayEnv -. supplies upstream credentials .-> Gateway
    Runtime -. OTLP traces when enabled .-> Collector
    Collector -->|LangSmith API key held here| LangSmith
    Runtime -. container output .-> Logs
    Gateway -. request logs and metrics .-> Logs
```

## One ticket, one short-lived session

1. The launcher reads the Jira issue's labels and accepts at most one app ID
   that matches the configured Jenkins-folder allowlist. It asks Jira for
   labels on the host; the agent container does not get Jira REST credentials.
2. The launcher creates a one-run client certificate and calls the session
   token issuer over mutual TLS with the issue key and app ID.
3. The issuer maps the certificate identity to a configured agent identity,
   creates a uniquely named temporary Keycloak user, and assigns that user's
   baseline agent role plus the matching Jenkins-folder role, if an approved
   app ID was supplied.
4. Keycloak issues a JWT with the agent ID, ticket key, and allowed Jenkins
   folder claims. The token lifetime is five minutes. The issuer removes the
   temporary Keycloak user after token issuance; the already issued JWT remains
   usable until it expires.
5. The launcher writes the token to a permission-restricted temporary file and
   mounts it read-only at `/run/secrets/mcp_gateway_token`. The disposable
   runtime reads the token into memory for gateway requests. The launcher
   removes the token, certificate, and private key when the run ends.

The gateway validates the JWT signature, issuer, and audience against Keycloak.
Its generated policy applies the configured agent role, model allowlist, and
MCP tool allowlist. Ticket guardrails reject Jira reads, comments, or status
transitions that target a different issue. Jenkins guardrails check the
requested folder path against the session's Jenkins role. If no approved app
label exists, the session receives no Jenkins-folder role; other authorized
tools remain available.

## Credential boundaries

| Component | Credentials it handles |
| --- | --- |
| Host launcher | Jira credentials to read labels; local CA private key; short-lived mTLS client key and token file during one run |
| Session token issuer | Keycloak admin credentials and server-side TLS key; it returns only the short-lived session token |
| Jira MCP | Jira API credentials used for ticket reads, transitions, and comments |
| Agentgateway | OpenAI API key, GitHub personal access token, AWS credentials, and the session-signing key |
| Agent runtime | No service API keys in environment variables; only non-secret settings and a read-only token-file path. The bearer token is read from that file and held in process memory for gateway calls. |
| OpenTelemetry Collector | LangSmith API key used to export traces |

The runtime sends model requests to Agentgateway's OpenAI-compatible endpoint;
it does not connect directly to OpenAI. GitHub and AWS credentials are used on
the gateway side. The runtime calls their MCP tools through the authenticated
gateway. The runtime image/container is created for one ticket and removed
afterward.

## Tracing and logs

The runtime writes process output to container logs, and Agentgateway provides
request logs and metrics. Treat these as operational data: access-control them
and avoid logging tokens, tool arguments, or results that may contain ticket
data. LangSmith tracing is a separate path and is disabled by default. When
enabled, runtime traces go over OTLP to the OpenTelemetry Collector, which holds
the LangSmith API key and forwards the trace. The key is not passed to the
runtime. Traces can include ticket context, so enable tracing only where that
data is allowed.

## Network boundaries

The runtime reaches the MCP gateway and model proxy over the private Compose
network. The MCP servers and Keycloak admin interface are not exposed on public
interfaces. The launcher binds the local development endpoints to loopback;
the session token issuer uses mTLS on its loopback-published port. This is a
local development architecture; use a production workload identity and
transport-security setup before exposing services beyond the host.
