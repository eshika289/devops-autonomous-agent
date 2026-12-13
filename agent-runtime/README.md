# Autonomous ticket agent

Each invocation processes exactly one Jira ticket. Supply the complete ticket
object as JSON in `JIRA_TICKET_JSON`; accepted payloads include a top-level
`key` and `summary`, or the standard Jira `key` and `fields.summary` shape.
The agent does not discover or batch open tickets.

For an in-scope ticket, the workflow has three stages:

1. The `scope_evaluation` task determines whether the ticket is in scope for
   DevOps investigation.
2. The `investigation` task identifies root cause, gathers evidence, and performs or proposes the
   smallest relevant mitigation. Create a pull request when a repository
   change is warranted.
3. The `outcome_review` task independently post-evaluates the evidence and
   outcome, then posts the final resolution status and rationale to Jira.

Each agent's `system_prompt.md` is stored in that agent's directory.

Out-of-scope tickets receive an ineligibility comment and stop after stage one.
Tickets with a previous ineligibility comment are skipped to avoid duplicate
work and comments.
