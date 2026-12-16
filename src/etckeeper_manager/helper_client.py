"""App-side client for invoking the privileged helper."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Mapping
from typing import Protocol, cast

from etckeeper_manager.helper.errors import HelperError


class HelperClient(Protocol):
    """Interface used by the web app to call the privileged helper."""

    def call(
        self, op: str, params: Mapping[str, object] | None = None
    ) -> dict[str, object]:
        """Invoke one helper operation and return its data payload."""
        ...


class HelperUnavailableError(Exception):
    """Raised when the helper cannot be executed or violates the protocol."""


Runner = Callable[[list[str], str, float], subprocess.CompletedProcess[str]]


def _default_runner(
    args: list[str], text: str, timeout: float
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        input=text,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


class SudoHelperClient:
    """Invoke the root helper through a no-argument sudo allowlist."""

    def __init__(
        self,
        command: str = "/usr/local/libexec/etckeeper-manager-helper",
        timeout: float = 30.0,
        runner: Callable[[list[str], str, float], subprocess.CompletedProcess[str]]
        | None = None,
    ) -> None:
        self.command = command
        self.timeout = timeout
        self._runner: Runner = runner or _default_runner

    def call(
        self, op: str, params: Mapping[str, object] | None = None
    ) -> dict[str, object]:
        payload = {"op": op, "params": dict(params or {})}
        text = json.dumps(payload)
        args = ["sudo", "-n", self.command]
        try:
            completed = self._runner(args, text, self.timeout)
        except subprocess.TimeoutExpired as exc:
            raise HelperUnavailableError("Helper command timed out") from exc
        except FileNotFoundError as exc:
            raise HelperUnavailableError("sudo or helper command not found") from exc
        except OSError as exc:
            raise HelperUnavailableError(f"Failed to run helper: {exc}") from exc
        if completed.returncode != 0:
            stderr = (completed.stderr or "").strip()
            raise HelperUnavailableError(
                f"Helper command failed ({completed.returncode}): {stderr}"
            )
        try:
            response = json.loads(completed.stdout)
        except (json.JSONDecodeError, TypeError) as exc:
            raise HelperUnavailableError("Helper returned malformed JSON") from exc
        if not isinstance(response, dict):
            raise HelperUnavailableError("Helper returned a non-object response")
        ok = response.get("ok")
        if ok is True:
            data = response.get("data")
            if not isinstance(data, dict):
                raise HelperUnavailableError(
                    "Helper success response is missing a data object"
                )
            return cast(dict[str, object], data)
        if ok is False:
            error = response.get("error")
            if not isinstance(error, dict):
                raise HelperUnavailableError(
                    "Helper error response is missing an error object"
                )
            code = error.get("code")
            message = error.get("message")
            details = error.get("details", {})
            if (
                not isinstance(code, str)
                or not isinstance(message, str)
                or not isinstance(details, dict)
            ):
                raise HelperUnavailableError("Helper error response is malformed")
            raise HelperError(code, message, cast(dict[str, object], details))
        raise HelperUnavailableError("Helper response is missing the ok flag")
