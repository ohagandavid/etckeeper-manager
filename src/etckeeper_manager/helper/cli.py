"""Root helper entrypoint: JSON protocol and internal hook commands."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from typing import TextIO

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.service import HelperPaths, HelperService


def _emit_json(stream: TextIO, payload: dict[str, object]) -> None:
    stream.write(json.dumps(payload))
    stream.write("\n")
    stream.flush()


def _error_payload(
    code: str, message: str, details: dict[str, object] | None = None
) -> dict[str, object]:
    return {
        "ok": False,
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
        },
    }


def _handle_protocol(
    service: HelperService,
    stdin: TextIO,
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    raw = stdin.read()
    try:
        request = json.loads(raw)
    except json.JSONDecodeError:
        _emit_json(
            stdout,
            _error_payload("INVALID_REQUEST", "Request is not valid JSON"),
        )
        return 0
    if not isinstance(request, dict):
        _emit_json(
            stdout,
            _error_payload("INVALID_REQUEST", "Request must be a JSON object"),
        )
        return 0
    op = request.get("op")
    if not isinstance(op, str) or not op:
        _emit_json(
            stdout,
            _error_payload("INVALID_REQUEST", "Request is missing an op string"),
        )
        return 0
    raw_params = request.get("params", {})
    if raw_params is None:
        raw_params = {}
    if not isinstance(raw_params, dict):
        _emit_json(
            stdout,
            _error_payload("INVALID_REQUEST", "Request params must be an object"),
        )
        return 0
    params: Mapping[str, object] = raw_params
    try:
        data = service.handle(op, params)
    except HelperError as exc:
        _emit_json(
            stdout,
            _error_payload(exc.code, exc.message, exc.details),
        )
        return 0
    except Exception as exc:
        print(
            f"etckeeper-manager-helper fatal error: {exc}",
            file=stderr,
        )
        return 1
    _emit_json(stdout, {"ok": True, "data": data})
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    paths: HelperPaths | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    input_stream = stdin if stdin is not None else sys.stdin
    output_stream = stdout if stdout is not None else sys.stdout
    error_stream = stderr if stderr is not None else sys.stderr
    service = HelperService(paths if paths is not None else HelperPaths())
    if not args:
        return _handle_protocol(service, input_stream, output_stream, error_stream)
    if len(args) != 1:
        print(
            "usage: etckeeper-manager-helper "
            "[--reap|--guard-commit|--guard-apt|"
            "--record-apt-head|--tag-apt]",
            file=error_stream,
        )
        return 2
    mode = args[0]
    if mode in ("--guard-commit", "--guard-apt"):
        try:
            message = (
                service.guard_commit()
                if mode == "--guard-commit"
                else service.guard_apt()
            )
        except Exception as exc:
            print(
                f"etckeeper-manager-helper guard failed: {exc}",
                file=error_stream,
            )
            return 1
        if message is not None:
            print(message, file=error_stream)
            return 1
        return 0
    if mode == "--reap":
        try:
            service.reap()
        except Exception as exc:
            print(
                f"etckeeper-manager-helper reap failed: {exc}",
                file=error_stream,
            )
            return 1
        return 0
    if mode == "--record-apt-head":
        try:
            service.apt_pre()
        except Exception as exc:
            print(
                f"etckeeper-manager-helper record-apt-head failed: {exc}",
                file=error_stream,
            )
        return 0
    if mode == "--tag-apt":
        try:
            service.apt_post()
        except Exception as exc:
            print(
                f"etckeeper-manager-helper tag-apt failed: {exc}",
                file=error_stream,
            )
        return 0
    print(f"unknown helper option: {mode}", file=error_stream)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
