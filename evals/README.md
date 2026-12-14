# Agent evaluations

Golden-truth cases describe one ticket-created event and the expected behavior
of one complete ticket lifecycle. Keep cases independent of live Jira, Jenkins,
GitHub, and AWS accounts; `mock_tools` and `mock_model` provide scripted
responses for deterministic runs.

## Golden-truth organization

Cases are grouped by outcome:

- `golden_truth/out_of_scope/`: tickets that should be declined without starting
  investigation.
- `golden_truth/unresolved/`: in-scope tickets where evidence is gathered but
  the issue cannot safely be resolved.
- `golden_truth/resolved_with_pr/`: issues with a confirmed root cause and a
  relevant repository fix submitted as a pull request.

Keep case-specific supporting files next to their case, commonly under a
`fixtures/` subdirectory. A mock tool result can load a text fixture with
`{"$fixture": "fixtures/broken_healthcheck.py"}`. Fixture paths are resolved
relative to the case file and may not escape that case's directory. The runner
discovers JSON cases recursively, so new outcome folders are picked up
automatically.

## Case format

Each JSON case file under `golden_truth/` contains:

- `case_id`, `description`, and `tags` for identification and filtering.
- `ticket_created.ticket` as the event payload for the single-ticket run.
- `mock_tools` keyed by `server.tool`, with each tool's response sequence under `result`.
- `mock_model` with scripted scope, investigation, and outcome-review model responses.
- `expect.tool_calls` with `required`, `forbidden`, `ordered`, or `exact` checks.
- Optional `live_tool_catalog`, `live_mock_tools`, and `live_expect` overrides for live model comparisons. Use these to give a scenario only relevant tools, provide repeatable mock responses, and assert outcomes without requiring the scripted model's exact arguments.
- `expect.end_state` with expected values addressed by dotted paths in the runner's returned state; optional `output_contains` checks literal output evidence such as a PR URL.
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

## Run the agent evaluations

By default, the runner executes the real LangGraph workflow with scripted model
responses and mocked MCP tools. This verifies routing, tool usage, evidence
handling, final Jira comments, and the normalized end state without calling
live services. LangSmith tracing is disabled for eval runs.

```sh
./.venv/bin/python -m evals.run
```

Run a single case or print normalized results:

```sh
./.venv/bin/python -m evals.run --case failed-build-investigated
./.venv/bin/python -m evals.run --json
```

To evaluate live models while keeping all MCP tools mocked, set
`OPENAI_API_KEY` and pass one or more model names. The scripted baseline runs
alongside each requested live model. Repeat `--model` to compare models against
the same cases. Each live model/case pair runs three times by default; the
scripted baseline runs once. Reports show deterministic pass counts such as
`2/3` and judge score averages across the attempts:

```sh
OPENAI_API_KEY=... ./.venv/bin/python -m evals.run \
  --model gpt-4.1 --model gpt-4o-mini
```

For an OpenAI-compatible endpoint, also set `OPENAI_BASE_URL`. Live model runs
can make different tool calls and produce different text, so they may fail a
case's deterministic expectations even when the response is useful. These runs
do not call live Jira, GitHub, Jenkins, or AWS services. Configured `mock_tools`
responses are used, and unconfigured gateway tools return a recorded no-op
error. Live runs call the configured model API and may incur costs; the case's
`mock_model` responses are bypassed.
Use `--runs N` to change the number of live attempts; for example, `--runs 5`
runs each live model/case pair five times. The average judge score uses the
successful judge scores available for those attempts.

Run the optional semantic judge with `OPENAI_API_KEY` set. It assigns each
judged attempt a score from 0 to 100; these scores do not change deterministic
pass/fail results. The final summary averages scores per case across attempts,
then reports the per-model score sum and average. Judge calls run for every
attempt and may incur costs:

```sh
OPENAI_API_KEY=... ./.venv/bin/python -m evals.run \
  --model gpt-4.1 --model gpt-4o-mini --judge
```

Use `--judge-model` to choose a judge model independently. Without `--model`,
the agent itself uses scripted responses and the optional judge still uses a
live model.

Write a self-contained HTML report with deterministic checks and all included
models. `--html` writes `report.html` in the current directory; pass a path to
choose another destination. The report includes model and result filters, so
you can isolate one model or show failures only:

```sh
./.venv/bin/python -m evals.run --model gpt-4o-mini --judge --html
./.venv/bin/python -m evals.run --model gpt-4o-mini --model gpt-4.1 \
  --judge --html eval-report.html
```

Unit tests are kept separately in `tests/`; run them from the repository root
with:

```sh
./.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

When adding a case, provide `mock_model` responses for the stages exercised and
script every required MCP response under `mock_tools`. Keep network access and
real credentials out of deterministic golden-truth runs.
