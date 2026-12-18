"""Root helper entrypoint: JSON protocol and internal hook commands."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Sequence
from typing import TextIO

from etckeeper_manager.helper.constants import DEFAULT_HELPER_SOCKET
from etckeeper_manager.helper.protocol import handle_request
from etckeeper_manager.helper.service import HelperPaths, HelperService
from etckeeper_manager.helper.socket_server import HelperSocketServer


def _emit_json(stream: TextIO, payload: dict[str, object]) -> None:
    stream.write(json.dumps(payload))
    stream.write("\n")
    stream.flush()


def _handle_protocol(
    service: HelperService,
    stdin: TextIO,
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    raw = stdin.read()
    try:
        response = handle_request(service, raw)
    except Exception as exc:
        print(
            f"etckeeper-manager-helper fatal error: {exc}",
            file=stderr,
        )
        return 1
    _emit_json(stdout, response)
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
    if args and args[0] == "--serve":
        socket_path = DEFAULT_HELPER_SOCKET
        allowed_value = os.environ.get("ETCKEEPER_MANAGER_ALLOWED_UID")
        index = 1
        try:
            while index < len(args):
                option = args[index]
                if option == "--socket" and index + 1 < len(args):
                    socket_path = args[index + 1]
                    index += 2
                elif option == "--allowed-uid" and index + 1 < len(args):
                    allowed_value = args[index + 1]
                    index += 2
                else:
                    raise ValueError
            allowed_uid = int(allowed_value) if allowed_value is not None else -1
            if allowed_uid < 0:
                raise ValueError
        except ValueError:
            print(
                "usage: etckeeper-manager-helper --serve [--socket PATH] "
                "[--allowed-uid UID]",
                file=error_stream,
            )
            return 2
        try:
            with HelperSocketServer(
                socket_path, allowed_uid, paths=paths, stderr=error_stream
            ) as server:
                server.serve_forever()
        except OSError as exc:
            print(f"etckeeper-manager-helper socket failed: {exc}", file=error_stream)
            return 1
        return 0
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
