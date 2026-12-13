"""Loading and validation for golden-truth evaluation cases."""

import json
from pathlib import Path
from typing import Any


class InvalidCaseError(ValueError):
	"""Raised when a golden-truth case does not follow the case contract."""


def load_case(path: str | Path) -> dict[str, Any]:
	case_path = Path(path)
	try:
		case = json.loads(case_path.read_text(encoding="utf-8"))
	except (OSError, json.JSONDecodeError) as error:
		raise InvalidCaseError(f"{case_path}: {error}") from error
	validate_case(case, source=str(case_path))
	return case


def validate_case(case: Any, source: str = "case") -> None:
	if not isinstance(case, dict):
		_raise(source, "must be a JSON object")

	for field in ("case_id", "description", "tags", "ticket_created", "mock_tools", "expect"):
		if field not in case:
			_raise(source, f"missing required field '{field}'")

	if not isinstance(case["case_id"], str) or not case["case_id"].strip():
		_raise(source, "'case_id' must be a non-empty string")
	if not isinstance(case["description"], str) or not case["description"].strip():
		_raise(source, "'description' must be a non-empty string")
	if not isinstance(case["tags"], list) or not all(
		isinstance(tag, str) for tag in case["tags"]
	):
		_raise(source, "'tags' must be an array of strings")

	event = case["ticket_created"]
	if not isinstance(event, dict) or not isinstance(event.get("ticket"), dict):
		_raise(source, "'ticket_created.ticket' must be an object")
	if not isinstance(case["mock_tools"], dict):
		_raise(source, "'mock_tools' must be an object keyed by 'server.tool'")
	for tool_key, responses in case["mock_tools"].items():
		if not isinstance(tool_key, str) or "." not in tool_key:
			_raise(source, f"mock tool key {tool_key!r} must use 'server.tool' format")
		if not isinstance(responses, list) or not all(
			isinstance(response, dict) and "result" in response
			for response in responses
		):
			_raise(source, f"mock tool '{tool_key}' must map to response objects with 'result'")

	expect = case["expect"]
	if not isinstance(expect, dict):
		_raise(source, "'expect' must be an object")
	tool_expectations = expect.get("tool_calls", {})
	if not isinstance(tool_expectations, dict):
		_raise(source, "'expect.tool_calls' must be an object")
	for key in ("required", "forbidden", "ordered", "exact"):
		if key in tool_expectations and not isinstance(tool_expectations[key], list):
			_raise(source, f"'expect.tool_calls.{key}' must be an array")
	for group in ("required", "forbidden"):
		for call in tool_expectations.get(group, []):
			_validate_call_match(call, f"expect.tool_calls.{group}", source)
	for index, sequence in enumerate(tool_expectations.get("ordered", [])):
		if not isinstance(sequence, list) or not sequence:
			_raise(source, f"'expect.tool_calls.ordered[{index}]' must be a non-empty array")
		for call in sequence:
			_validate_call_match(call, f"expect.tool_calls.ordered[{index}]", source)
	for call in tool_expectations.get("exact", []):
		_validate_call_match(call, "expect.tool_calls.exact", source)
	if "end_state" in expect and not isinstance(expect["end_state"], dict):
		_raise(source, "'expect.end_state' must be an object keyed by dotted state paths")

	judge = case.get("judge")
	if judge is not None:
		if not isinstance(judge, dict):
			_raise(source, "'judge' must be an object")
		if judge.get("enabled", False):
			if not isinstance(judge.get("criteria"), list) or not judge["criteria"]:
				_raise(source, "enabled judge requires a non-empty 'criteria' array")
			if not isinstance(judge.get("reference_facts", []), list):
				_raise(source, "'judge.reference_facts' must be an array")


def _validate_call_match(value: Any, field: str, source: str) -> None:
	if not isinstance(value, dict):
		_raise(source, f"'{field}' entries must be objects")
	if not isinstance(value.get("server"), str) or not value["server"]:
		_raise(source, f"'{field}' entries require a non-empty 'server'")
	if not isinstance(value.get("tool"), str) or not value["tool"]:
		_raise(source, f"'{field}' entries require a non-empty 'tool'")
	if "arguments" in value and not isinstance(value["arguments"], dict):
		_raise(source, f"'{field}.arguments' must be an object")


def _raise(source: str, message: str) -> None:
	raise InvalidCaseError(f"{source}: {message}")