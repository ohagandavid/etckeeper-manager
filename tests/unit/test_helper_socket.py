import json
import os
import socket
import stat
import threading
import time
from pathlib import Path

import pytest

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper.service import HelperPaths, HelperService
from etckeeper_manager.helper.socket_server import HelperSocketServer
from etckeeper_manager.helper_client import (
    HelperUnavailableError,
    UnixSocketHelperClient,
)
from tests.support import git, init_repo, make_stub_etckeeper


def _paths(tmp_path) -> HelperPaths:
    repo = init_repo(tmp_path / "etc")
    (repo / "a").write_text("1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "one")
    return HelperPaths(
        etc_dir=repo,
        state_dir=tmp_path / "state",
        run_dir=tmp_path / "run",
        etckeeper_bin=str(make_stub_etckeeper(tmp_path / "etckeeper")),
    )


@pytest.fixture
def running_server(tmp_path):
    server = HelperSocketServer(
        tmp_path / "helper.sock", os.getuid(), paths=_paths(tmp_path)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_socket_round_trip_success_and_helper_error(running_server) -> None:
    assert stat.S_IMODE(os.stat(running_server.socket_path).st_mode) == 0o660
    client = UnixSocketHelperClient(running_server.socket_path)
    assert isinstance(client.call("status"), dict)
    with pytest.raises(HelperError) as exc:
        client.call("unknown-op")
    assert exc.value.code == "UNKNOWN_OP"


def test_socket_rejects_wrong_uid(tmp_path, monkeypatch) -> None:
    server = HelperSocketServer(
        tmp_path / "helper.sock", os.getuid() + 1, paths=_paths(tmp_path)
    )
    called: list[str] = []
    monkeypatch.setattr(server.service, "handle", lambda *a: called.append("x"))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(HelperUnavailableError):
            UnixSocketHelperClient(server.socket_path, timeout=1).call("status")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert called == []


def test_socket_rejects_oversized_request(tmp_path) -> None:
    server = HelperSocketServer(
        tmp_path / "helper.sock",
        os.getuid(),
        paths=_paths(tmp_path),
        max_request_bytes=32,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.connect(str(server.socket_path))
            connection.sendall(b"x" * 64)
            connection.shutdown(socket.SHUT_WR)
            response = json.loads(connection.recv(4096))
        assert response["ok"] is False
        assert response["error"]["code"] == "REQUEST_TOO_LARGE"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_service_serializes_concurrent_handlers(tmp_path) -> None:
    service = HelperService(_paths(tmp_path))
    active = 0
    max_active = 0
    guard = threading.Lock()

    def slow_status(params):
        nonlocal active, max_active
        with guard:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.05)
        with guard:
            active -= 1
        return {}

    service._ops["status"] = slow_status
    threads = [
        threading.Thread(target=service.handle, args=("status", {})) for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=2)
    assert max_active == 1


def test_socket_refuses_regular_file(tmp_path) -> None:
    path = tmp_path / "helper.sock"
    path.write_text("keep")
    with pytest.raises(FileExistsError):
        HelperSocketServer(path, os.getuid())
    assert path.read_text() == "keep"


def test_root_server_owns_runtime_parent_for_operator_group(
    tmp_path, monkeypatch
) -> None:
    parent = tmp_path / "runtime"
    path = parent / "helper.sock"
    chowns: list[tuple[Path, int, int]] = []
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        os, "chown", lambda target, uid, gid: chowns.append((Path(target), uid, gid))
    )
    server = HelperSocketServer(path, 1000, socket_gid=4242, paths=_paths(tmp_path))
    try:
        assert (parent, 0, 4242) in chowns
        assert (path, 0, 4242) in chowns
        assert stat.S_IMODE(parent.stat().st_mode) == 0o750
    finally:
        server.server_close()


def test_client_rejects_malformed_response(tmp_path) -> None:
    path = tmp_path / "bad.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen()

    def respond() -> None:
        connection, _ = listener.accept()
        with connection:
            connection.recv(4096)
            connection.recv(1)
            connection.sendall(json.dumps(["bad"]).encode())
        listener.close()

    thread = threading.Thread(target=respond)
    thread.start()
    with pytest.raises(HelperUnavailableError):
        UnixSocketHelperClient(path).call("status")
    thread.join(timeout=2)
