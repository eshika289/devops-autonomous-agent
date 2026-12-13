The Compose stack runs Agentgateway in front of Jenkins and Jira MCP servers. The
unified MCP endpoint is `http://localhost:3000/mcp`; the Jenkins service itself
is private to the Compose network.

## Start

From the repository root, run:

```sh
docker compose --env-file agent-gateway/.env -f agent-gateway/docker-compose.yml up -d
```

The workspace VS Code MCP configuration is in `.vscode/mcp.json`. After starting
the stack, enable the `devops-tools` server and use its tools from Copilot Chat.
VS Code prompts for a Keycloak bearer token. Agentgateway checks realm roles for
tool access and Jenkins folder scope. See `agent-gateway/README.md` for local user
and role setup.

The Jenkins MCP container connects to Jenkins running on the host laptop at
`http://host.docker.internal:8080`. Docker Desktop maps `host.docker.internal`
to the host; `localhost` inside the container would refer to the container
itself. This URL is fixed in Compose so a shell `JENKINS_URL` value cannot
accidentally override it. For authenticated Jenkins instances, export
`JENKINS_USER` and `JENKINS_TOKEN` in the shell before starting Compose.

## Tools

- `getCurrentUser()`
- `getJobsInFolder(folder_path)`
- `getFolders(folder_path)`
- `getLastBuildMetadata(job_path)`
- `getConsoleText(job_path, build_number=None)`
- `getJobConfig(job_path)`

Every `folder_path` or `job_path` must begin with a folder assigned to the
Keycloak identity, such as `APP-01` or `APP-01/deploy`. Assign a matching
`jenkins-APP-01` realm role. Empty paths, empty path segments, and `.`/`..`
segments are rejected by Agentgateway and the Jenkins server's local path
validation.