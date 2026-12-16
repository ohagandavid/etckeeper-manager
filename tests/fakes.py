"""Test fake for the privileged helper client."""

from __future__ import annotations

from collections.abc import Callable, Mapping

ResponseValue = (
    dict[str, object]
    | BaseException
    | Callable[[Mapping[str, object]], dict[str, object]]
)


class FakeHelper:
    """Record helper calls and return configured responses or exceptions."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.responses: dict[str, object] = {}

    def call(
        self, op: str, params: Mapping[str, object] | None = None
    ) -> dict[str, object]:
        recorded = dict(params or {})
        self.calls.append((op, recorded))
        if op not in self.responses:
            raise AssertionError(f"Unexpected helper operation: {op}")
        response = self.responses[op]
        if isinstance(response, BaseException):
            raise response
        if callable(response):
            result = response(recorded)
        else:
            result = response
        if isinstance(result, BaseException):
            raise result
        if not isinstance(result, dict):
            raise AssertionError(f"FakeHelper response for {op} is not a dict")
        return result
