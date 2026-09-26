This repository runs a Flask gateway and a Jenkins MCP server. The gateway is
available at `http://localhost:3000/mcp/jenkins` and forwards MCP Streamable HTTP
requests to the Jenkins MCP container.

## Start

From the repository root, run:

```sh
docker compose -f mcp_servers/docker-compose.yml up --build
```

The workspace VS Code MCP configuration is in `.vscode/mcp.json`. After starting
the stack, enable the `jenkins` server when VS Code prompts, then use its tools
from Copilot Chat. VS Code prompts for an agent bearer token. On each tool call,
the server resolves the token's policy from the issuer and rejects tools or
folder scopes not allowed by that policy.

The Jenkins MCP container connects to Jenkins running on the host laptop at
`http://host.docker.internal:8080`. Docker Desktop maps `host.docker.internal`
to the host; `localhost` inside the container would refer to the container
itself. This URL is fixed in Compose so a shell `JENKINS_URL` value cannot
accidentally override it. For authenticated Jenkins instances, export
`JENKINS_USER` and `JENKINS_TOKEN` in the shell before starting Compose.

## Tools

- `getJobsInFolder(folder_path)`
- `getFolders(folder_path)`
- `getLastBuildMetadata(job_path)`
- `getConsoleText(job_path, build_number=None)`
- `getJobConfig(job_path)`

Every `folder_path` or `job_path` must begin with a folder assigned to the
bearer token, such as `APP-01` or `APP-01/deploy`. Empty/root paths, another
APP folder, empty path segments, and `.`/`..` segments are rejected.