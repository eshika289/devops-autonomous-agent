The Jira MCP server is available through the gateway at
`http://localhost:3000/mcp/jira`. It uses the scoped Atlassian API token
configured on the server; MCP clients do not need to provide a bearer token.

Set `JIRA_API_TOKEN` and `JIRA_USEREMAIL` in `mcp_servers/.env`, then start the
stack from the repository root:

```sh
docker compose -f mcp_servers/docker-compose.yml up --build
```

The cloud ID and project key default to this demo site and `DS`. The optional
`JIRA_ACCEPTANCE_CRITERIA_FIELD` should be set to a Jira custom field ID if the
site has an Acceptance Criteria field. The current demo site does not expose
one in its Jira field catalog.

## Tools

- `getOpenStories()` returns all Story issues in the configured project whose
  status is `To Do`, including summary, description, status, comments, and
  acceptance criteria when configured.
- `addComment(issue_key, comment)` adds a comment to an issue.
- `moveStoryToInProgress(issue_key)` assigns an issue to the Jira account
  authenticated by the MCP server, then transitions it to `In Progress`.
- `moveStoryToInReview(issue_key)` transitions an issue to `In Review`.