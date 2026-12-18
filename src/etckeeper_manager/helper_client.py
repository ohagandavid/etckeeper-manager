"""App-side client for invoking the helper over a Unix socket."""

from __future__ import annotations

import json
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, cast

from etckeeper_manager.helper.constants import DEFAULT_HELPER_SOCKET
from etckeeper_manager.helper.errors import HelperError


class HelperClient(Protocol):
    """Interface used by the web app to call the privileged helper."""

    def call(
        self, op: str, params: Mapping[str, object] | None = None
    ) -> dict[str, object]:
        """Invoke one helper operation and return its data payload."""
        ...


class HelperUnavailableError(Exception):
    """Raised when the helper cannot be reached or violates the protocol."""


class UnixSocketHelperClient:
    """Invoke helper operations through its local Unix-domain socket."""

    def __init__(
        self,
        socket_path: str | Path = DEFAULT_HELPER_SOCKET,
        timeout: float = 30.0,
    ) -> None:
        self.socket_path = str(socket_path)
        self.timeout = timeout

    def call(
        self, op: str, params: Mapping[str, object] | None = None
    ) -> dict[str, object]:
        payload = json.dumps({"op": op, "params": dict(params or {})}).encode("utf-8")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(self.timeout)
                connection.connect(self.socket_path)
                connection.sendall(payload)
                connection.shutdown(socket.SHUT_WR)
                chunks: list[bytes] = []
                while chunk := connection.recv(65536):
                    chunks.append(chunk)
        except TimeoutError as exc:
            raise HelperUnavailableError("Helper socket timed out") from exc
        except OSError as exc:
            raise HelperUnavailableError(
                f"Failed to communicate with helper: {exc}"
            ) from exc
        try:
            response = json.loads(b"".join(chunks))
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError) as exc:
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
