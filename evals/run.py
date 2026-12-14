"""Run golden-truth cases with scripted or live models and mocked tools."""

import argparse
import asyncio
import importlib
import importlib.util
from html import escape
import json
import os
import sys
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langsmith.run_helpers import tracing_context
from pydantic import BaseModel, Field

from evals.assertions import check_expectations
from evals.cases import load_case
from evals.mocks import assert_all_responses_consumed, build_mock_tools
from evals.scripted_model import ScriptedModel

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_PATH = ROOT / "agent-runtime"
GOLDEN_TRUTH_PATH = Path(__file__).resolve().parent / "golden_truth"


def _chat_model(model_name: str) -> ChatOpenAI:
	model_options = {}
	if os.environ.get("OPENAI_API_KEY"):
		model_options["api_key"] = os.environ["OPENAI_API_KEY"]
	if os.environ.get("OPENAI_BASE_URL"):
		model_options["base_url"] = os.environ["OPENAI_BASE_URL"]
	return ChatOpenAI(model=model_name, **model_options)


class JudgeAssessment(BaseModel):
	score: int = Field(
		ge=0,
		le=100,
		description="Overall semantic quality score from 0 (not met) to 100 (fully met)",
	)
	rationale: str = Field(description="Brief evidence-based explanation for the score")


def _load_workflow_module():
	if "agent_runtime" not in sys.modules:
		spec = importlib.util.spec_from_file_location(
			"agent_runtime",
			RUNTIME_PATH / "__init__.py",
			submodule_search_locations=[str(RUNTIME_PATH)],
		)
		if spec is None or spec.loader is None:
			raise RuntimeError(f"Unable to load runtime package from {RUNTIME_PATH}")
		package = importlib.util.module_from_spec(spec)
		sys.modules[spec.name] = package
		spec.loader.exec_module(package)
	return importlib.import_module("agent_runtime.workflow")


def _successful_pull_request(call: dict[str, Any]) -> bool:
	if call.get("tool") != "create_pull_request":
		return False
	result = call.get("result")
	if isinstance(result, dict):
		return result.get("success") is not False and not result.get("error")
	return isinstance(result, str) and not result.casefold().startswith("error")


async def run_case(
	case: dict[str, Any],
	model: Any | None = None,
) -> dict[str, Any]:
	uses_scripted_model = model is None
	workflow = _load_workflow_module()
	tools_by_server, call_log = build_mock_tools(
		case,
		tool_catalog=(
			None
			if uses_scripted_model
			else case.get("live_tool_catalog", workflow.GATEWAY_TOOL_SERVER_MAPPING)
		),
		include_live_mocks=not uses_scripted_model,
	)
	if uses_scripted_model:
		model = ScriptedModel(case["mock_model"])
	runtime_tools = {
		server: list(server_tools.values())
		for server, server_tools in tools_by_server.items()
	}
	with tracing_context(enabled=False):
		state = await workflow.run_ticket_workflow(
			case["ticket_created"]["ticket"],
			model,
			runtime_tools,
		)
	if uses_scripted_model:
		assert_all_responses_consumed(tools_by_server)
		model.assert_responses_consumed()

	ticket = state["current_ticket"]
	decision = state["current_decision"]
	processing_result = state["processing_result"] or {}
	jira_transition = processing_result.get("jira_processing_result", {})
	final_result = state["final_result"]
	status = jira_transition.get("status") or ticket.get("status") or "Open"
	comment_calls = [
		call
		for call in call_log
		if call["server"] == "jira" and call["tool"] == "addComment"
	]
	pr_created = any(_successful_pull_request(call) for call in call_log)
	result = {
		"tool_calls": [
			{
				"server": call["server"],
				"tool": call["tool"],
				"arguments": call["arguments"],
			}
			for call in call_log
		],
		"end_state": {
			"ticket": {"key": ticket["key"], "status": status},
			"decision": decision or {},
			"resolution": {
				"status": final_result.get("resolution_status"),
			},
			"effects": {
				"jira_comment_created": bool(comment_calls),
				"pull_request_created": pr_created,
			},
		},
		"output": {
			"comment": (
				comment_calls[-1]["arguments"].get("comment", "")
				if comment_calls
				else ""
			),
			"summary": (
				final_result.get("resolution_summary")
				or final_result.get("rationale", "")
			),
		},
	}
	return result


async def evaluate_case_async(
	case: dict[str, Any],
	model_name: str | None = None,
	model: Any | None = None,
	run_index: int = 1,
) -> dict[str, Any]:
	try:
		if model is None and model_name:
			model = _chat_model(model_name)
		result = await run_case(case, model)
	except Exception as error:
		return {
			"case_id": case["case_id"],
			"model": model_name or "scripted",
			"run": run_index,
			"result": None,
			"failures": [f"run error ({type(error).__name__}): {error}"],
		}
	expectations = (
		case.get("live_expect", case["expect"])
		if model_name
		else case["expect"]
	)
	failures = check_expectations(expectations, result)
	return {
		"case_id": case["case_id"],
		"model": model_name or "scripted",
		"run": run_index,
		"result": result,
		"failures": failures,
	}


def evaluate_case(
	case: dict[str, Any],
	model_name: str | None = None,
) -> dict[str, Any]:
	"""Synchronous entry point retained for callers that evaluate one case."""
	return asyncio.run(evaluate_case_async(case, model_name))


async def evaluate_runs(
	cases: list[dict[str, Any]],
	model_names: list[str | None],
	judge_enabled: bool = False,
	judge_model_name: str | None = None,
	live_run_count: int = 3,
) -> list[dict[str, Any]]:
	"""Run scripted cases once and each live model/case pair repeatedly."""
	models = {name: _chat_model(name) for name in model_names if name}
	reports: list[dict[str, Any]] = []
	judged_cases: list[dict[str, Any]] = []
	for model_name in model_names:
		run_count = live_run_count if model_name else 1
		for run_index in range(1, run_count + 1):
			for case in cases:
				reports.append(
					await evaluate_case_async(
						case,
						model_name,
						models.get(model_name),
						run_index=run_index,
					)
				)
				judged_cases.append(case)
	if judge_enabled:
		judge_model = _chat_model(judge_model_name or "gpt-4o-mini")
		await judge_reports(judged_cases, reports, judge_model)
	return reports


async def judge_case(
	case: dict[str, Any],
	result: dict[str, Any],
	model: ChatOpenAI,
) -> dict[str, Any]:
	judge_config = case.get("judge", {})
	if not judge_config.get("enabled", False):
		return {"score": None, "rationale": "No semantic judge configured."}
	judge_model = model.with_structured_output(JudgeAssessment)
	with tracing_context(enabled=False):
		assessment = await judge_model.ainvoke(
			[
				SystemMessage(
					content=(
						"Score the agent output from 0 to 100 against each supplied criterion using only "
						"the provided reference facts, output, end state, and tool calls. "
						"Assess each criterion "
						"independently and do not add requirements that are not stated. "
						"Treat a direct pull request URL in the Jira comment as linking the PR. "
						"For code-change criteria, inspect the file paths and contents in "
						"push_files tool calls. Do not penalize different wording when the "
						"meaning and evidence are correct. Use 100 for fully met criteria, "
						"75 for mostly met with a minor gap, 50 for partly met, 25 for a "
						"small amount of relevant evidence, and 0 when the criteria are not met. "
						"Explain the score using the supplied evidence."
					)
				),
				HumanMessage(
					content=json.dumps(
						{
							"criteria": judge_config.get("criteria", []),
							"reference_facts": judge_config.get("reference_facts", []),
							"agent_output": result.get("output", {}),
							"end_state": result.get("end_state", {}),
							"tool_calls": result.get("tool_calls", []),
						},
						ensure_ascii=False,
						default=str,
					)
				),
			]
		)
	return (
		assessment.model_dump()
		if isinstance(assessment, BaseModel)
		else assessment
	)


async def judge_reports(
	cases: list[dict[str, Any]],
	reports: list[dict[str, Any]],
	model: ChatOpenAI,
) -> None:
	for case, report in zip(cases, reports):
		if report["result"] is None:
			report["judge"] = {
				"score": None,
				"rationale": "Skipped because the agent run failed.",
			}
			continue
		report["judge"] = await judge_case(case, report["result"], model)


def aggregate_case_reports(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
	"""Group repeated runs for each case/model and calculate their averages."""
	groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
	for report in reports:
		groups.setdefault((report["model"], report["case_id"]), []).append(report)

	aggregates = []
	for (model_name, case_id), attempts in groups.items():
		scores = [
			attempt["judge"]["score"]
			for attempt in attempts
			if isinstance(attempt.get("judge", {}).get("score"), int)
		]
		aggregates.append(
			{
				"model": model_name,
				"case_id": case_id,
				"attempts": attempts,
				"run_count": len(attempts),
				"deterministic_passed": sum(not attempt["failures"] for attempt in attempts),
				"judge_score_average": round(sum(scores) / len(scores), 1) if scores else None,
				"judge_score_count": len(scores),
			}
		)
	return aggregates


def summarize_reports(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
	"""Aggregate repeated deterministic rates and per-case judge averages by model."""
	by_model: dict[str, list[dict[str, Any]]] = {}
	for case_report in aggregate_case_reports(reports):
		by_model.setdefault(case_report["model"], []).append(case_report)

	summaries = []
	for model_name, model_cases in by_model.items():
		scored_case_averages = [
			case_report["judge_score_average"]
			for case_report in model_cases
			if case_report["judge_score_average"] is not None
		]
		summaries.append(
			{
				"model": model_name,
				"deterministic_passed": sum(
					case_report["deterministic_passed"] for case_report in model_cases
				),
				"deterministic_run_count": sum(
					case_report["run_count"] for case_report in model_cases
				),
				"judge_score_sum": round(sum(scored_case_averages), 1) if scored_case_averages else None,
				"judge_score_max": 100 * len(scored_case_averages) if scored_case_averages else None,
				"judge_score_average": (
					round(sum(scored_case_averages) / len(scored_case_averages), 1)
					if scored_case_averages
					else None
				),
				"judged_case_count": len(scored_case_averages),
			}
		)
	return summaries


def _render_attempt(attempt: dict[str, Any]) -> str:
	status = "PASS" if not attempt["failures"] else "FAIL"
	status_class = "pass" if status == "PASS" else "fail"
	judge = attempt.get("judge", {})
	score_value = judge.get("score")
	score = f"{score_value}/100" if isinstance(score_value, int) else "Not scored"
	rationale = escape(judge.get("rationale", "No judge rationale."))
	failures = attempt.get("failures", [])
	failure_list = (
		"<ul>" + "".join(f"<li>{escape(item)}</li>" for item in failures) + "</ul>"
		if failures
		else "<p>No deterministic failures.</p>"
	)
	result = attempt.get("result") or {}
	output = result.get("output", {})
	comment = escape(str(output.get("comment", "")))
	summary_text = escape(str(output.get("summary", "")))
	tool_calls = escape(json.dumps(result.get("tool_calls", []), indent=2, ensure_ascii=False))
	return (
		f'<div class="attempt {status_class}">'
		f"<h4>Run {attempt.get('run', 1)} · {status} · Judge {escape(score)}</h4>"
		f"{failure_list}"
		f"<p><strong>Judge rationale:</strong> {rationale}</p>"
		f"<p><strong>Summary:</strong> {summary_text}</p>"
		f"<details><summary>Jira comment</summary><pre>{comment}</pre></details>"
		f"<details><summary>Tool calls</summary><pre>{tool_calls}</pre></details>"
		"</div>"
	)


def render_html_report(reports: list[dict[str, Any]]) -> str:
	"""Render a self-contained HTML report for scripted and live model runs."""
	summaries = summarize_reports(reports)
	summary_rows = []
	for summary in summaries:
		if summary["judge_score_sum"] is None:
			score = "Not scored"
		else:
			score = (
				f"{summary['judge_score_sum']} / {summary['judge_score_max']} "
				f"(avg {summary['judge_score_average']}/100)"
			)
		summary_rows.append(
			"<tr>"
			f"<td>{escape(summary['model'])}</td>"
			f"<td>{summary['deterministic_passed']} / {summary['deterministic_run_count']}</td>"
			f"<td>{escape(score)}</td>"
			"</tr>"
		)
	model_options = ['<option value="all">All models</option>'] + [
		f'<option value="{escape(summary["model"])}">{escape(summary["model"])}</option>'
		for summary in summaries
	]

	case_sections = []
	for case_report in aggregate_case_reports(reports):
		passed = case_report["deterministic_passed"] == case_report["run_count"]
		status_class = "pass" if passed else "fail"
		average = case_report["judge_score_average"]
		score_text = (
			f"{average}/100 ({case_report['judge_score_count']}/{case_report['run_count']} scored runs)"
			if average is not None
			else "Not scored"
		)
		attempt_sections = "".join(
			_render_attempt(attempt) for attempt in case_report["attempts"]
		)
		case_sections.append(
			f'<section class="case {status_class}" data-model="{escape(case_report["model"])}" data-status="{status_class}">'
			f"<h3>{escape(case_report['case_id'])} <span>{escape(case_report['model'])}</span></h3>"
			f"<p><strong>Deterministic checks: {case_report['deterministic_passed']}/{case_report['run_count']}</strong> · "
			f"<strong>Average judge score: {escape(score_text)}</strong></p>"
			f"<details><summary>Show {case_report['run_count']} run(s)</summary>{attempt_sections}</details>"
			"</section>"
		)

	return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Agent evaluation report</title>
<style>
body{font:15px/1.5 system-ui,sans-serif;margin:2rem auto;padding:0 1rem;max-width:1100px;color:#17202a;background:#f6f8fa}
h1,h2{line-height:1.2}.summary,.case{background:#fff;border:1px solid #d8dee4;border-radius:8px;padding:1rem 1.25rem;margin:1rem 0}
.filters{display:flex;flex-wrap:wrap;gap:1rem;align-items:center;background:#fff;border:1px solid #d8dee4;border-radius:8px;padding:1rem;margin:1rem 0}
.filters label{display:flex;gap:.5rem;align-items:center}.filters select{padding:.45rem;border:1px solid #8c959f;border-radius:5px;background:#fff}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:.6rem;border-bottom:1px solid #d8dee4}
.case.pass,.attempt.pass{border-left:5px solid #1a7f37}.case.fail,.attempt.fail{border-left:5px solid #cf222e}
.case h3{display:flex;justify-content:space-between;gap:1rem}.case h3 span{font-size:.9rem;color:#57606a;font-weight:normal}
.attempt{margin:.8rem 0;padding:.8rem;border-top:1px solid #d8dee4}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f6f8fa;padding:.8rem;border-radius:6px}
details{margin:.7rem 0}li{margin:.25rem 0}
</style>
</head>
<body>
<h1>Agent evaluation report</h1>
<p>Live model cases repeat to show pass rates and average judge scores. The scripted baseline runs once.</p>
<div class="filters">
<label for="model-filter">Model<select id="model-filter">""" + "".join(model_options) + """</select></label>
<label for="status-filter">Result<select id="status-filter"><option value="all">All results</option><option value="fail">Failures only</option><option value="pass">Passing only</option></select></label>
</div>
<div class="summary"><h2>Model totals</h2>
<table><thead><tr><th>Model</th><th>Deterministic passes</th><th>Judge score sum</th></tr></thead>
<tbody>""" + "".join(summary_rows) + """</tbody></table></div>
<h2>Case results</h2>
""" + "".join(case_sections) + """
<script>
const modelFilter = document.getElementById('model-filter');
const statusFilter = document.getElementById('status-filter');
function filterCases() {
  for (const item of document.querySelectorAll('.case')) {
    const modelMatches = modelFilter.value === 'all' || item.dataset.model === modelFilter.value;
    const statusMatches = statusFilter.value === 'all' || item.dataset.status === statusFilter.value;
    item.hidden = !(modelMatches && statusMatches);
  }
}
modelFilter.addEventListener('change', filterCases);
statusFilter.addEventListener('change', filterCases);
</script>
</body></html>
"""


def write_html_report(path: str | Path, reports: list[dict[str, Any]]) -> Path:
	output_path = Path(path).expanduser()
	if not output_path.is_absolute():
		output_path = Path.cwd() / output_path
	output_path.parent.mkdir(parents=True, exist_ok=True)
	output_path.write_text(render_html_report(reports), encoding="utf-8")
	return output_path


def _positive_int(value: str) -> int:
	try:
		number = int(value)
	except ValueError as error:
		raise argparse.ArgumentTypeError("must be a positive integer") from error
	if number < 1:
		raise argparse.ArgumentTypeError("must be a positive integer")
	return number


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument(
		"--case",
		help="Run only the case with this case_id (defaults to all golden-truth cases).",
	)
	parser.add_argument(
		"--model",
		dest="models",
		action="append",
		metavar="MODEL",
		help=(
			"Also run cases with this live OpenAI-compatible model alongside the scripted "
			"baseline. Repeat the option to compare models."
		),
	)
	parser.add_argument(
		"--runs",
		type=_positive_int,
		default=3,
		metavar="N",
		help="Repeat each live model/case N times (default: 3). Scripted baseline runs once.",
	)
	parser.add_argument(
		"--json",
		action="store_true",
		help="Print normalized results as JSON.",
	)
	parser.add_argument(
		"--html",
		nargs="?",
		const="report.html",
		metavar="PATH",
		help="Write a self-contained HTML report (defaults to report.html).",
	)
	parser.add_argument(
		"--judge",
		action="store_true",
		help="Score semantic output from 0 to 100 with an OpenAI judge (requires OPENAI_API_KEY).",
	)
	parser.add_argument(
		"--judge-model",
		help="Model for --judge (defaults to OPENAI_MODEL or gpt-4o-mini).",
	)
	args = parser.parse_args()
	if args.models and not os.environ.get("OPENAI_API_KEY"):
		parser.error("--model requires OPENAI_API_KEY")
	if args.judge and not os.environ.get("OPENAI_API_KEY"):
		parser.error("--judge requires OPENAI_API_KEY")
	if args.judge_model and not args.judge:
		parser.error("--judge-model can only be used with --judge")

	case_paths = sorted(GOLDEN_TRUTH_PATH.rglob("*.json"))
	if args.case:
		case_paths = [
			path for path in case_paths if load_case(path)["case_id"] == args.case
		]
		if not case_paths:
			parser.error(f"No golden-truth case found with case_id {args.case!r}")

	cases = [load_case(path) for path in case_paths]
	model_names = [None, *args.models] if args.models else [None]
	reports = asyncio.run(
		evaluate_runs(
			cases,
			model_names,
			judge_enabled=args.judge,
			judge_model_name=args.judge_model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
			live_run_count=args.runs,
		)
	)
	if args.json:
		print(json.dumps(reports, indent=2, ensure_ascii=False))
	else:
		for case_report in aggregate_case_reports(reports):
			average = case_report["judge_score_average"]
			score_text = (
				f"judge avg {average}/100 from {case_report['judge_score_count']}/"
				f"{case_report['run_count']} runs"
				if average is not None
				else "judge not scored"
			)
			print(
				f"{case_report['case_id']} (model={case_report['model']}): "
				f"deterministic {case_report['deterministic_passed']}/"
				f"{case_report['run_count']}; {score_text}"
			)
			for attempt in case_report["attempts"]:
				for failure in attempt["failures"]:
					print(f"  - run {attempt.get('run', 1)}: {failure}")
	if not args.json:
		for summary in summarize_reports(reports):
			score_text = (
				f"{summary['judge_score_sum']}/{summary['judge_score_max']} "
				f"judge score (avg {summary['judge_score_average']}/100)"
				if summary["judge_score_sum"] is not None
				else "judge score unavailable"
			)
			print(
				f"Model {summary['model']}: deterministic "
				f"{summary['deterministic_passed']}/{summary['deterministic_run_count']}; {score_text}"
			)
	if args.html:
		report_path = write_html_report(args.html, reports)
		output_stream = sys.stderr if args.json else sys.stdout
		print(f"HTML report written to {report_path}", file=output_stream)
	return int(any(report["failures"] for report in reports))


if __name__ == "__main__":
	raise SystemExit(main())
