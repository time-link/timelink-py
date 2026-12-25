"""The search for a free port for a Kleio server. No Docker: sockets only.

A server that stopped leaves its port in TIME_WAIT for a minute when it
closed the connections itself (as the proxy of Docker does on Linux): the
port must be seen as free all the same, since Docker can publish on it, and a
port where something listens must not.
"""

import socket

import pytest

from timelink.kleio.kleio_server import _port_is_free, find_free_port


def _unused_port() -> int:
    """A port nothing uses, as the system gives them"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _plain_bind_works(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _server_that_stopped_closing_its_connection(port: int) -> None:
    """A server on ``port`` with one connection, which it closes itself before it stops

    As the proxy of Docker listens: with SO_REUSEADDR. On Linux a bind with
    SO_REUSEADDR goes over such a connection in TIME_WAIT only when the socket
    that left it had the flag too.
    """
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", port))
    listener.listen(1)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.connect(("127.0.0.1", port))
            server_side, _ = listener.accept()
            server_side.close()  # the server closes first: its end goes to TIME_WAIT
            assert client.recv(1) == b"", "the client is told that the server closed"
    finally:
        listener.close()


def test_a_port_nothing_uses_is_free():
    port = _unused_port()

    assert _port_is_free(port) is True
    assert find_free_port(port, port) == port


@pytest.mark.parametrize("address", ["127.0.0.1", "0.0.0.0"])
def test_a_port_a_server_listens_on_is_not_free(address):
    """Whoever answers there would get the requests meant for the Kleio server"""
    port = _unused_port()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((address, port))
        listener.listen(1)

        assert _port_is_free(port) is False
        with pytest.raises(OSError, match="No free ports"):
            find_free_port(port, port)


def test_a_port_a_stopped_server_left_in_time_wait_is_free():
    port = _unused_port()
    _server_that_stopped_closing_its_connection(port)

    assert _plain_bind_works(port) is False, "in TIME_WAIT, the port is taken for a plain bind"
    assert _port_is_free(port) is True, "but Docker binds with SO_REUSEADDR and takes it"
    assert find_free_port(port, port) == port
