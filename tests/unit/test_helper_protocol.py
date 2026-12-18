from collections.abc import Mapping
from typing import cast

import pytest

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.protocol import error_payload, handle_request
from etckeeper_manager.helper.service import HelperService


class StubService:
    def __init__(
        self,
        result: object = None,
        error: HelperError | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple[str, Mapping[str, object]]] = []

    def handle(self, op: str, params: Mapping[str, object]) -> object:
        self.calls.append((op, params))
        if self.error is not None:
            raise self.error
        return self.result


def test_error_payload_includes_default_and_explicit_details() -> None:
    assert error_payload("E", "bad") == {
        "ok": False,
        "error": {"code": "E", "message": "bad", "details": {}},
    }
    assert error_payload("E", "bad", {"x": 1})["error"] == {
        "code": "E",
        "message": "bad",
        "details": {"x": 1},
    }


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("not json", "Request is not valid JSON"),
        ("[]", "Request must be a JSON object"),
        ('"status"', "Request must be a JSON object"),
        ("{}", "Request is missing an op string"),
        ('{"op": 3}', "Request is missing an op string"),
        ('{"op": ""}', "Request is missing an op string"),
        ('{"op": "status", "params": []}', "Request params must be an object"),
    ],
)
def test_handle_request_rejects_invalid_requests(raw: str, message: str) -> None:
    stub = StubService()
    response = handle_request(cast(HelperService, stub), raw)
    assert response == {
        "ok": False,
        "error": {"code": "INVALID_REQUEST", "message": message, "details": {}},
    }
    assert stub.calls == []


def test_handle_request_rejects_non_string_input() -> None:
    stub = StubService()
    response = handle_request(
        cast(HelperService, stub),
        None,  # type: ignore[arg-type]
    )
    assert response["ok"] is False
    assert response["error"] == {
        "code": "INVALID_REQUEST",
        "message": "Request is not valid JSON",
        "details": {},
    }


def test_handle_request_treats_null_params_as_empty_mapping() -> None:
    stub = StubService(result={"head": None})
    response = handle_request(
        cast(HelperService, stub), '{"op": "status", "params": null}'
    )
    assert response == {"ok": True, "data": {"head": None}}
    assert stub.calls == [("status", {})]


def test_handle_request_returns_service_data() -> None:
    stub = StubService(result={"ok": True})
    response = handle_request(
        cast(HelperService, stub),
        '{"op": "compare", "params": {"path": "a.conf"}}',
    )
    assert response == {"ok": True, "data": {"ok": True}}
    assert stub.calls == [("compare", {"path": "a.conf"})]


def test_handle_request_maps_helper_error_to_protocol_error() -> None:
    stub = StubService(
        error=HelperError("TREE_DIRTY", "Tree has changes", {"paths": ["a.conf"]})
    )
    response = handle_request(cast(HelperService, stub), '{"op": "edit_file"}')
    assert response == {
        "ok": False,
        "error": {
            "code": "TREE_DIRTY",
            "message": "Tree has changes",
            "details": {"paths": ["a.conf"]},
        },
    }
