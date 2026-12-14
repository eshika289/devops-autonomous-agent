"""Deterministic ChatModel substitute for golden-truth workflow evaluations."""

from copy import deepcopy
from typing import Any

from langchain_core.messages import AIMessage


class ScriptedModelError(AssertionError):
	"""Raised when a workflow's model calls do not match its scripted responses."""


class ScriptedModel:
	def __init__(self, scripts: dict[str, Any]) -> None:
		self._responses = {
			"scope_evaluation": scripts.get("scope_evaluation"),
			"investigation": deepcopy(scripts.get("investigation", [])),
			"outcome_review": deepcopy(scripts.get("outcome_review")),
		}
		self._investigation_index = 0
		self._structured_calls: dict[str, int] = {}

	def with_structured_output(self, schema: type):
		schema_name = schema.__name__
		stage = {
			"TicketEvaluation": "scope_evaluation",
			"PostEvaluation": "outcome_review",
		}.get(schema_name)
		if stage is None:
			raise ScriptedModelError(f"Unexpected structured model schema: {schema_name}")
		return _StructuredRunnable(self, stage, schema)

	def bind_tools(self, _: list[Any]):
		return _InvestigationRunnable(self)

	def assert_responses_consumed(self) -> None:
		for stage in ("scope_evaluation", "outcome_review"):
			expected_calls = int(self._responses[stage] is not None)
			if self._structured_calls.get(stage, 0) != expected_calls:
				raise ScriptedModelError(
					f"{stage} expected {expected_calls} structured call(s), got "
					f"{self._structured_calls.get(stage, 0)}"
				)
		responses = self._responses["investigation"]
		if self._investigation_index != len(responses):
			remaining = len(responses) - self._investigation_index
			raise ScriptedModelError(
				f"investigation has {remaining} unconsumed scripted response(s)"
			)


class _StructuredRunnable:
	def __init__(self, model: ScriptedModel, stage: str, schema: type) -> None:
		self._model = model
		self._stage = stage
		self._schema = schema

	async def ainvoke(self, _: Any) -> Any:
		response = self._model._responses.get(self._stage)
		if not isinstance(response, dict):
			raise ScriptedModelError(f"Missing structured response for {self._stage}")
		self._model._structured_calls[self._stage] = (
			self._model._structured_calls.get(self._stage, 0) + 1
		)
		return self._schema.model_validate(response)


class _InvestigationRunnable:
	def __init__(self, model: ScriptedModel) -> None:
		self._model = model

	async def ainvoke(self, _: Any) -> AIMessage:
		responses = self._model._responses["investigation"]
		index = self._model._investigation_index
		if index >= len(responses):
			raise ScriptedModelError(
				"investigation requested a model response after its script was exhausted"
			)
		response = responses[index]
		self._model._investigation_index += 1
		tool_calls = [
			{
				"name": call["name"],
				"args": call.get("arguments", {}),
				"id": call.get("id", f"eval-tool-call-{index}-{call_index}"),
				"type": "tool_call",
			}
			for call_index, call in enumerate(response.get("tool_calls", []))
		]
		return AIMessage(content=response.get("content", ""), tool_calls=tool_calls)
