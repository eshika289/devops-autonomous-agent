# DevOps Autonomous Agent

This project runs one Jira ticket in a disposable agent container. The runtime
uses a short-lived, ticket-scoped Keycloak token to reach Agentgateway; it does
not receive service API keys as environment variables.

```mermaid
flowchart LR
    Jira[Jira issue and labels] --> Launcher[Host launcher]
    Launcher -->|mTLS: issue key + allowlisted app ID| Issuer[Session token issuer]
    Issuer <--> IdP[Keycloak identity provider]
    Issuer -->|short-lived token| TokenFile[Read-only token file]
    TokenFile --> Runtime[Disposable agent runtime]
    Runtime -->|Bearer token: MCP calls| Gateway[Agentgateway]
    Runtime -->|Bearer token: model requests| Gateway
    Gateway <--> |JWT validation and policy| IdP
    Gateway --> MCPs[Jira, Jenkins, GitHub, and AWS MCPs]
    Gateway --> LLM[OpenAI model provider]
    Runtime -. optional OTLP traces .-> Collector[OpenTelemetry Collector]
    Collector --> LangSmith[LangSmith]
    Runtime -. container output .-> Logs[Container and gateway logs]
    Gateway -. request logs and metrics .-> Logs
```

Each ticket gets its own temporary identity, ticket claim, and optional
Jenkins-folder role. Runtime secrets stay outside the agent container, and
tracing is disabled by default. See [the architecture guide](docs/architecture.md)
for the full request flow, isolation boundaries, credential placement, and
logging behavior.

## Guides

- [Architecture and session isolation](docs/architecture.md)
- [Runtime setup and workflow](agent-runtime/README.md)
- [Gateway setup and policies](agent-gateway/README.md)
- [Agent evaluations](evals/README.md)
