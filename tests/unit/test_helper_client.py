import json
import socket
import threading

import pytest

from etckeeper_manager.helper.errors import HelperError
from etckeeper_manager.helper_client import (
    HelperUnavailableError,
    UnixSocketHelperClient,
)


def test_client_parses_success_and_error(tmp_path) -> None:
    path = tmp_path / "helper.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen()

    def respond() -> None:
        connection, _ = server.accept()
        with connection:
            request = json.loads(connection.recv(4096))
            assert request == {"op": "status", "params": {}}
            connection.recv(1)
            connection.sendall(b'{"ok":true,"data":{"x":1}}\n')
        connection, _ = server.accept()
        with connection:
            connection.recv(4096)
            connection.recv(1)
            connection.sendall(
                b'{"ok":false,"error":{"code":"NOPE","message":"no","details":{}}}\n'
            )

    thread = threading.Thread(target=respond)
    thread.start()
    client = UnixSocketHelperClient(path)
    assert client.call("status") == {"x": 1}
    with pytest.raises(HelperError) as exc:
        client.call("status")
    assert exc.value.code == "NOPE"
    thread.join(timeout=2)
    server.close()


def test_client_unavailable_socket(tmp_path) -> None:
    client = UnixSocketHelperClient(tmp_path / "missing.sock", timeout=0.1)
    with pytest.raises(HelperUnavailableError):
        client.call("status")
