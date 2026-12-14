The Jira MCP server is available through Agentgateway at
`http://localhost:3000/mcp`. Clients authenticate to Agentgateway with a
Keycloak access token; the scoped Atlassian API token stays server-side.

Set `JIRA_API_TOKEN` and `JIRA_USEREMAIL` in `agent-gateway/.env`, then start the
stack from the repository root:

```sh
docker compose --env-file agent-gateway/.env -f agent-gateway/docker-compose.yml up -d --build
```

The cloud ID and project key default to this demo site and `DS`. The optional
`JIRA_ACCEPTANCE_CRITERIA_FIELD` should be set to a Jira custom field ID if the
site has an Acceptance Criteria field. The current demo site does not expose
one in its Jira field catalog.

## Tools

- `getOpenStories()` returns all Story issues in the configured project whose
  status is `To Do`, including summary, description, status, comments, and
  acceptance criteria when configured.
- `getIssue(issue_key)` returns one issue's key, summary, description, status,
  and comments for a single-ticket agent invocation.
- `addComment(issue_key, comment)` adds a comment to an issue.
- `moveStoryToInProgress(issue_key)` assigns an issue to the Jira account
  authenticated by the MCP server, then transitions it to `In Progress`.
- `moveStoryToInReview(issue_key)` transitions an issue to `In Review`.