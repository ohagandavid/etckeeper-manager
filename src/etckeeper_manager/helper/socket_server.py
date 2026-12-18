"""AF_UNIX JSON transport for the privileged helper."""

from __future__ import annotations

import grp
import json
import os
import socket
import socketserver
import stat
import struct
import sys
import threading
from pathlib import Path
from typing import Any, TextIO

from etckeeper_manager.helper.constants import (
    DEFAULT_HELPER_GROUP,
    DEFAULT_HELPER_SOCKET,
    MAX_CONCURRENT_CLIENTS,
    MAX_REQUEST_BYTES,
    REQUEST_TIMEOUT_SECONDS,
)
from etckeeper_manager.helper.protocol import error_payload, handle_request
from etckeeper_manager.helper.service import HelperPaths, HelperService


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        server = self.server
        assert isinstance(server, HelperSocketServer)
        self.request.settimeout(server.request_timeout)
        chunks: list[bytes] = []
        total = 0
        try:
            while True:
                chunk = self.request.recv(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > server.max_request_bytes:
                    self.wfile.write(
                        (
                            json.dumps(
                                error_payload(
                                    "REQUEST_TOO_LARGE",
                                    "Helper request is too large",
                                )
                            )
                            + "\n"
                        ).encode("utf-8")
                    )
                    self.wfile.flush()
                    return
                chunks.append(chunk)
        except TimeoutError:
            print("helper socket: timed out reading request", file=server.stderr)
            return
        except OSError as exc:
            print(f"helper socket: read failed: {exc}", file=server.stderr)
            return
        raw = b"".join(chunks).decode("utf-8", errors="replace")
        try:
            response = handle_request(server.service, raw)
        except Exception as exc:
            print(f"etckeeper-manager-helper fatal error: {exc}", file=server.stderr)
            response = {
                "ok": False,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "Helper operation failed",
                    "details": {},
                },
            }
        self.wfile.write((json.dumps(response) + "\n").encode("utf-8"))
        self.wfile.flush()


class HelperSocketServer(socketserver.ThreadingUnixStreamServer):
    """Concurrent Unix socket server; call serve_forever and server_close normally."""

    daemon_threads = True
    allow_reuse_address = False

    def __init__(
        self,
        socket_path: str | Path = DEFAULT_HELPER_SOCKET,
        allowed_uid: int = 0,
        *,
        paths: HelperPaths | None = None,
        stderr: TextIO | None = None,
        socket_gid: int | None = None,
        max_request_bytes: int = MAX_REQUEST_BYTES,
        request_timeout: float = REQUEST_TIMEOUT_SECONDS,
        max_concurrent_clients: int = MAX_CONCURRENT_CLIENTS,
    ) -> None:
        self.socket_path = Path(socket_path)
        self.allowed_uid = allowed_uid
        self.service = HelperService(paths if paths is not None else HelperPaths())
        self.stderr = stderr if stderr is not None else sys.stderr
        self.max_request_bytes = max_request_bytes
        self.request_timeout = request_timeout
        if allowed_uid < 0:
            raise ValueError("allowed_uid must be non-negative")
        if max_request_bytes <= 0 or request_timeout <= 0:
            raise ValueError("request limits must be positive")
        if max_concurrent_clients <= 0:
            raise ValueError("max_concurrent_clients must be positive")
        if socket_gid is None:
            try:
                socket_gid = grp.getgrnam(DEFAULT_HELPER_GROUP).gr_gid
            except KeyError:
                if os.geteuid() == 0:
                    raise RuntimeError(
                        f"group {DEFAULT_HELPER_GROUP!r} does not exist"
                    ) from None
                socket_gid = os.getegid()
        self.socket_gid = socket_gid
        self._semaphore = threading.BoundedSemaphore(max_concurrent_clients)
        parent = self.socket_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        if os.geteuid() == 0:
            os.chown(parent, 0, self.socket_gid)
            os.chmod(parent, 0o750)
        try:
            mode = self.socket_path.lstat().st_mode
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISSOCK(mode):
                raise FileExistsError(
                    f"Refusing to remove non-socket: {self.socket_path}"
                )
            self.socket_path.unlink()
        super().__init__(str(self.socket_path), _Handler)
        if os.geteuid() == 0:
            os.chown(self.socket_path, 0, self.socket_gid)
        os.chmod(self.socket_path, 0o660)

    def process_request(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: Any,
    ) -> None:
        peer_socket = request if isinstance(request, socket.socket) else request[1]
        try:
            credentials = peer_socket.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, 12
            )
            _pid, uid, _gid = struct.unpack("3i", credentials)
        except OSError as exc:
            print(
                f"helper socket: failed to verify peer credentials: {exc}",
                file=self.stderr,
            )
            self.shutdown_request(request)
            return
        if uid != self.allowed_uid:
            print(
                f"helper socket: rejected peer uid {uid}; "
                f"allowed uid is {self.allowed_uid}",
                file=self.stderr,
            )
            self.shutdown_request(request)
            return
        if not self._semaphore.acquire(blocking=False):
            print("helper socket: too many concurrent clients", file=self.stderr)
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._semaphore.release()
            raise

    def process_request_thread(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: Any,
    ) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._semaphore.release()

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            try:
                if stat.S_ISSOCK(self.socket_path.lstat().st_mode):
                    self.socket_path.unlink()
            except FileNotFoundError:
                pass
