"""Deterministic assertions shared by evaluation runners and tests."""

from collections.abc import Mapping, Sequence
from typing import Any


def check_expectations(expect: Mapping[str, Any], result: Mapping[str, Any]) -> list[str]:
	"""Return all deterministic expectation failures for one agent result."""
	failures: list[str] = []
	actual_calls = result.get("tool_calls", [])
	if not isinstance(actual_calls, list):
		return ["result.tool_calls must be an array"]
	tool_expectations = expect.get("tool_calls", {})

	for expected_call in tool_expectations.get("required", []):
		if not any(_call_matches(call, expected_call) for call in actual_calls):
			failures.append(f"required tool call did not occur: {_format_call(expected_call)}")

	for forbidden_call in tool_expectations.get("forbidden", []):
		if any(_call_matches(call, forbidden_call) for call in actual_calls):
			failures.append(f"forbidden tool call occurred: {_format_call(forbidden_call)}")

	for sequence_index, sequence in enumerate(tool_expectations.get("ordered", [])):
		if not _is_subsequence(sequence, actual_calls):
			formatted = " -> ".join(_format_call(call) for call in sequence)
			failures.append(f"required call order {sequence_index} was not observed: {formatted}")

	if "exact" in tool_expectations:
		expected_calls = tool_expectations["exact"]
		if not _exact_calls_equal(expected_calls, actual_calls):
			failures.append(
				"exact tool call trace mismatch: "
				f"expected {expected_calls!r}, got {actual_calls!r}"
			)

	actual_state = result.get("end_state", {})
	if not isinstance(actual_state, Mapping):
		failures.append("result.end_state must be an object")
	else:
		for state_path, expected_value in expect.get("end_state", {}).items():
			found, actual_value = _read_path(actual_state, state_path)
			if not found:
				failures.append(f"expected end-state path '{state_path}' was not present")
			elif actual_value != expected_value:
				failures.append(
					f"end-state mismatch at '{state_path}': "
					f"expected {expected_value!r}, got {actual_value!r}"
				)

	for output_path, expected_text in expect.get("output_contains", {}).items():
		found, actual_value = _read_path(result, output_path)
		if not found:
			failures.append(f"expected output path '{output_path}' was not present")
		elif not isinstance(actual_value, str) or expected_text not in actual_value:
			failures.append(
				f"output at '{output_path}' did not contain {expected_text!r}"
			)
	return failures


def _call_matches(actual: Any, expected: Mapping[str, Any]) -> bool:
	if not isinstance(actual, Mapping):
		return False
	if actual.get("server") != expected["server"] or actual.get("tool") != expected["tool"]:
		return False
	return _contains(actual.get("arguments", {}), expected.get("arguments", {}))


def _contains(actual: Any, expected: Any) -> bool:
	if isinstance(expected, Mapping):
		return isinstance(actual, Mapping) and all(
			key in actual and _contains(actual[key], value)
			for key, value in expected.items()
		)
	if isinstance(expected, list):
		return isinstance(actual, list) and len(actual) == len(expected) and all(
			_contains(actual_value, expected_value)
			for actual_value, expected_value in zip(actual, expected)
		)
	return actual == expected


def _is_subsequence(expected: Sequence[Mapping[str, Any]], actual: Sequence[Any]) -> bool:
	position = 0
	for actual_call in actual:
		if position < len(expected) and _call_matches(actual_call, expected[position]):
			position += 1
	return position == len(expected)


def _exact_calls_equal(expected: Sequence[Mapping[str, Any]], actual: Sequence[Any]) -> bool:
	if len(expected) != len(actual):
		return False
	for expected_call, actual_call in zip(expected, actual):
		if not isinstance(actual_call, Mapping):
			return False
		if actual_call.get("server") != expected_call["server"]:
			return False
		if actual_call.get("tool") != expected_call["tool"]:
			return False
		if actual_call.get("arguments", {}) != expected_call.get("arguments", {}):
			return False
	return True


def _read_path(value: Mapping[str, Any], path: str) -> tuple[bool, Any]:
	current: Any = value
	for segment in path.split("."):
		if not isinstance(current, Mapping) or segment not in current:
			return False, None
		current = current[segment]
	return True, current


def _format_call(call: Mapping[str, Any]) -> str:
	arguments = call.get("arguments")
	base = f"{call.get('server')}.{call.get('tool')}"
	return f"{base}({arguments!r})" if arguments else base
