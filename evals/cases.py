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
	case_dir = case_path.parent.resolve()
	case = _resolve_fixture_references(case, case_dir, str(case_path))
	return case


def _resolve_fixture_references(value: Any, case_dir: Path, source: str) -> Any:
	if isinstance(value, dict):
		if set(value) == {"$fixture"}:
			fixture_reference = value["$fixture"]
			if not isinstance(fixture_reference, str) or not fixture_reference:
				_raise(source, "'$fixture' must be a non-empty relative path")
			fixture_path = (case_dir / fixture_reference).resolve()
			try:
				fixture_path.relative_to(case_dir)
			except ValueError:
				_raise(source, f"fixture path escapes the case directory: {fixture_reference!r}")
			try:
				return fixture_path.read_text(encoding="utf-8")
			except OSError as error:
				_raise(source, f"cannot read fixture {fixture_reference!r}: {error}")
		return {
			key: _resolve_fixture_references(item, case_dir, source)
			for key, item in value.items()
		}
	if isinstance(value, list):
		return [_resolve_fixture_references(item, case_dir, source) for item in value]
	return value


def validate_case(case: Any, source: str = "case") -> None:
	if not isinstance(case, dict):
		_raise(source, "must be a JSON object")

	for field in (
		"case_id",
		"description",
		"tags",
		"ticket_created",
		"mock_tools",
		"mock_model",
		"expect",
	):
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
	for catalog_name in ("live_tool_catalog",):
		catalog = case.get(catalog_name)
		if catalog is not None and (
			not isinstance(catalog, dict)
			or any(
				not isinstance(server, str)
				or not isinstance(tool_names, list)
				or any(not isinstance(tool, str) for tool in tool_names)
				for server, tool_names in catalog.items()
			)
		):
			_raise(source, f"'{catalog_name}' must map server names to tool-name arrays")
	for tool_key, responses in case["mock_tools"].items():
		if not isinstance(tool_key, str) or "." not in tool_key:
			_raise(source, f"mock tool key {tool_key!r} must use 'server.tool' format")
		if not isinstance(responses, list) or not all(
			isinstance(response, dict) and "result" in response
			for response in responses
		):
			_raise(source, f"mock tool '{tool_key}' must map to response objects with 'result'")
	mock_model = case["mock_model"]
	if not isinstance(mock_model, dict):
		_raise(source, "'mock_model' must be an object")
	if not isinstance(mock_model.get("scope_evaluation"), dict):
		_raise(source, "'mock_model.scope_evaluation' must be an object")
	if not isinstance(mock_model.get("investigation"), list) or not all(
		isinstance(response, dict) for response in mock_model["investigation"]
	):
		_raise(source, "'mock_model.investigation' must be an array of response objects")
	if mock_model.get("outcome_review") is not None and not isinstance(
		mock_model.get("outcome_review"), dict
	):
		_raise(source, "'mock_model.outcome_review' must be an object or null")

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
	for expectations_name in ("expect", "live_expect"):
		expectations = case.get(expectations_name)
		if expectations is None:
			continue
		if not isinstance(expectations, dict):
			_raise(source, f"'{expectations_name}' must be an object")
		output_contains = expectations.get("output_contains", {})
		if not isinstance(output_contains, dict) or any(
			not isinstance(path, str) or not isinstance(text, str)
			for path, text in output_contains.items()
		):
			_raise(source, f"'{expectations_name}.output_contains' must map paths to text")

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
