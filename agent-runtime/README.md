# Autonomous ticket agent

Each invocation processes exactly one Jira ticket in a disposable Docker
container. The host-side launcher starts the gateway dependencies, creates a
fresh runtime container, and removes it when the run finishes:

```sh
bash scripts/run_ticket.sh OPS-123
```

The launcher asks for confirmation because the agent may transition the issue,
post Jira comments, and create a GitHub branch or pull request. `agent-runtime/`
contains the runtime package and Dockerfile; host-side ticket orchestration is
in `scripts/`.
The container entrypoint accepts one Jira issue key; lower-level runtime tests
can still supply `JIRA_TICKET_JSON`.

## Live Jira setup

Docker Compose v2, OpenSSL, curl, and Python 3 are required on the host. Agent
dependencies run inside the disposable container.

1. Make sure `agent-gateway/.env` has the local Keycloak admin credentials
   used by the running Keycloak container, Jira API settings,
   `OPENAI_API_KEY`, and `GITHUB_PERSONAL_ACCESS_TOKEN`. If enabling LangSmith
   tracing, put `LANGSMITH_API_KEY` here too. Keep this file private.
2. Copy `agent-runtime/.env.example` to `agent-runtime/.env` and set
   non-secret runtime options. Set `AGENT_RUNTIME_IDENTITY` to an identity
   configured under `agent-gateway/agent_identities/`. Its file defines the
   default model, tool permissions, and Keycloak role. Set
   `LANGSMITH_TRACING=true` to enable tracing.
3. Run the launcher from the repository root with the Jira issue key:

   ```sh
   bash scripts/run_ticket.sh OPS-123
   ```

The launcher reads the ticket labels to resolve one allowlisted app ID, creates
the local CA files if needed, then builds/starts the Jira MCP, gateway,
collector, and session token issuer; their dependent Keycloak and Jenkins
services are started by Compose as needed.
The runtime container connects to those services over the private Compose
network and does not need host ports or host-side Python dependencies.
The gateway also connects to GitHub's hosted MCP server and AWS's official
regional MCP endpoint. AWS credentials are configured in
`agent-gateway/.env` as `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, with
`AWS_SESSION_TOKEN` set when using temporary credentials.
After the one-time environment setup, no manual Keycloak user creation or
token copying is required.

For each run, the launcher creates a one-run mTLS certificate and requests a
token from the session token issuer, passing the issue key and the app ID it
resolved from Jira labels. The issuer creates a unique temporary Keycloak
identity for the mTLS-authenticated agent with that agent's baseline role and
only the matching Jenkins folder role. The token is passed through a
short-lived read-only file mount, never as an environment variable, and the
file is removed afterward. If no approved folder is labelled, Jenkins tools
are denied while other authorized tools can still run. The confirmation stays
because the workflow can transition Jira, post comments, or create a PR.

The runtime has no secret environment variables. The host launcher uses the
Jira API credentials from `agent-gateway/.env` to read issue labels; Keycloak
admin credentials are used only by the session token issuer. The CA private key
stays on the host. The runtime reads its short-lived gateway token from the mounted
file and keeps it in memory only while making authenticated requests.

The OpenAI API key, GitHub personal access token, and AWS credentials are used
only by Agentgateway. The runtime sends model requests to Agentgateway with
its short-lived Keycloak token; it does not connect to OpenAI, GitHub, or AWS
directly. The AWS endpoint is signed by Agentgateway.
LangSmith traces are sent to the OpenTelemetry Collector in the gateway stack.
The LangSmith API key is configured only for that collector, not for the
runtime. Tracing is disabled by default; enable it in the runtime `.env`
after setting the API key in `agent-gateway/.env`.

The `agent-devops-user` role controls the DevOps agent's tool and model
allowlists. AWS permissions are constrained by the IAM permissions of the
credentials in `agent-gateway/.env`; use a read-only identity. Jenkins access
additionally requires the matching `jenkins-<folder>` realm role from the
ticket's approved labels.

If automatic setup reports a Keycloak admin authentication error, the admin
credentials in `agent-gateway/.env` must match the credentials configured for
the running Keycloak instance. A 403 usually indicates missing realm roles or
an incorrect Jenkins folder role.

## Workflow

For an in-scope ticket, the workflow has three stages:

1. `scope_evaluation` determines whether the ticket is in scope for DevOps
   investigation.
2. `investigation` identifies root cause, gathers evidence, and performs or
   proposes the smallest relevant mitigation. It creates a pull request when
   a repository change is warranted.
3. `outcome_review` independently evaluates the evidence and posts the final
   resolution status and rationale to Jira.

Each agent's `system_prompt.md` is stored in that agent's directory. Out-of-
scope tickets receive an ineligibility comment and stop after stage one.
Tickets with a previous ineligibility comment are skipped to avoid duplicate
work and comments.
