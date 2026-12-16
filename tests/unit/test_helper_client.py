import json
import subprocess

import pytest

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper_client import SudoHelperClient


def test_client_parses_success_and_error() -> None:
    def ok(args, text, timeout):
        assert args[0:2] == ["sudo", "-n"]
        return subprocess.CompletedProcess(
            args, 0, json.dumps({"ok": True, "data": {"x": 1}}), ""
        )

    assert SudoHelperClient(runner=ok).call("status") == {"x": 1}

    def bad(args, text, timeout):
        payload = {
            "ok": False,
            "error": {"code": "NOPE", "message": "no", "details": {}},
        }
        return subprocess.CompletedProcess(args, 0, json.dumps(payload), "")

    with pytest.raises(HelperError) as exc:
        SudoHelperClient(runner=bad).call("status")
    assert exc.value.code == "NOPE"
