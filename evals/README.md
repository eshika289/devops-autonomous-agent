# Agent evaluations

Golden-truth cases describe one ticket-created event and the expected behavior of one complete ticket lifecycle. Keep cases independent of live Jira, Jenkins, GitHub, and AWS accounts; the `mock_tools` section is intended for a scripted MCP test adapter.

## Case format

Each JSON file in `golden_truth/` contains:

- `case_id`, `description`, and `tags` for identification and filtering.
- `ticket_created.ticket` as the event payload for the single-ticket run.
- `mock_tools` keyed by `server.tool`, with each tool's response sequence under `result`.
- `expect.tool_calls` with `required`, `forbidden`, `ordered`, or `exact` checks.
- `expect.end_state` with expected values addressed by dotted paths in the runner's returned state.
- Optional `judge` criteria and reference facts for a separate semantic evaluation pass.

`evals.mocks.build_mock_tools(case)` creates server-grouped tools with an async `ainvoke(arguments)` method, suitable for dependency injection into the agent. Each call consumes the next scripted result for that tool and is recorded in a shared chronological call log. A response may include `arguments` to require a recursive subset match. Call `assert_all_responses_consumed(...)` after the run so missing expected interactions fail instead of silently passing.

Call matches require the same `server` and `tool`. If `arguments` are supplied, they are a recursive subset match, so cases can constrain important arguments without freezing generated prose or unrelated fields. Each entry in `ordered` is an ordered subsequence; calls may occur between its entries. `exact` compares the complete call list, including order and full argument dictionaries, and should be reserved for narrow regressions. End-state values use strict equality.

The runner should return a normalized result with this shape:

```json
{
  "tool_calls": [
    {"server": "jira", "tool": "addComment", "arguments": {"issue_key": "OPS-101"}}
  ],
  "end_state": {
    "ticket": {"key": "OPS-101", "status": "Open"},
    "decision": {"candidate": false},
    "effects": {"jira_comment_created": true, "pull_request_created": false}
  },
  "output": {"comment": "...", "summary": "..."}
}
```

`output` is for the optional judge; deterministic checks must use `tool_calls` and `end_state` rather than generated text. Judge criteria should name semantic properties and include relevant facts, not prescribe exact wording.

## Local checks

Validate the fixture files and assertion helpers without credentials:

```sh
python3 -m unittest discover -s evals -p 'test_*.py'
```

The agent runner and scripted MCP adapter are intentionally not wired yet: the per-ticket execution interface is being redesigned. Keep fixture shape stable while that boundary settles, then connect a runner that injects mocks and returns the normalized result above. The LLM judge should be an opt-in command separate from deterministic tests.