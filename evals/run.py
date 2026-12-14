"""Run golden-truth cases with scripted or live models and mocked tools."""

import argparse
import asyncio
import importlib
import importlib.util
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
	passed: bool = Field(description="Whether the output satisfies every judge criterion")
	rationale: str = Field(description="Brief evidence-based explanation for the decision")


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
		tool_catalog=None if uses_scripted_model else workflow.GATEWAY_TOOL_SERVER_MAPPING,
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
) -> dict[str, Any]:
	try:
		if model is None and model_name:
			model = _chat_model(model_name)
		result = await run_case(case, model)
	except Exception as error:
		return {
			"case_id": case["case_id"],
			"model": model_name or "scripted",
			"result": None,
			"failures": [f"run error ({type(error).__name__}): {error}"],
		}
	failures = check_expectations(case["expect"], result)
	return {
		"case_id": case["case_id"],
		"model": model_name or "scripted",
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
) -> list[dict[str, Any]]:
	"""Run every requested model/case pair on one event loop."""
	models = {name: _chat_model(name) for name in model_names if name}
	reports: list[dict[str, Any]] = []
	judged_cases: list[dict[str, Any]] = []
	for model_name in model_names:
		for case in cases:
			reports.append(
				await evaluate_case_async(case, model_name, models.get(model_name))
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
		return {"passed": True, "rationale": "No semantic judge configured."}
	judge_model = model.with_structured_output(JudgeAssessment)
	with tracing_context(enabled=False):
		assessment = await judge_model.ainvoke(
			[
				SystemMessage(
					content=(
						"Evaluate the agent output against each supplied criterion using only "
						"the provided reference facts and output. Pass only if every criterion "
						"is satisfied. Do not penalize different wording when the meaning and "
						"evidence are correct."
					)
				),
				HumanMessage(
					content=json.dumps(
						{
							"criteria": judge_config.get("criteria", []),
							"reference_facts": judge_config.get("reference_facts", []),
							"agent_output": result.get("output", {}),
							"end_state": result.get("end_state", {}),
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
				"passed": False,
				"rationale": "Skipped because the agent run failed.",
			}
			continue
		report["judge"] = await judge_case(case, report["result"], model)
		if not report["judge"].get("passed", False):
			report["failures"].append(
				f"semantic judge failed: {report['judge'].get('rationale', '')}"
			)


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
			"Run cases with this live OpenAI-compatible model instead of the scripted "
			"model. Repeat the option to compare models."
		),
	)
	parser.add_argument(
		"--json",
		action="store_true",
		help="Print normalized results as JSON.",
	)
	parser.add_argument(
		"--judge",
		action="store_true",
		help="Run the optional OpenAI semantic judge (requires OPENAI_API_KEY).",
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
	model_names = args.models or [None]
	reports = asyncio.run(
		evaluate_runs(
			cases,
			model_names,
			judge_enabled=args.judge,
			judge_model_name=args.judge_model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
		)
	)
	if args.json:
		print(json.dumps(reports, indent=2, ensure_ascii=False))
	else:
		for report in reports:
			status = "PASS" if not report["failures"] else "FAIL"
			print(f"{status} {report['case_id']} (model={report['model']})")
			for failure in report["failures"]:
				print(f"  - {failure}")
	if not args.json:
		print(
			f"{sum(not report['failures'] for report in reports)}/{len(reports)} "
			"golden-truth cases passed"
		)
	return int(any(report["failures"] for report in reports))


if __name__ == "__main__":
	raise SystemExit(main())
