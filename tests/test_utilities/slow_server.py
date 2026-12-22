"""A web server that takes its time: it never finishes an answer."""

import socket
import ssl
import threading
from collections.abc import Iterator
from contextlib import contextmanager

HEADERS = b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n\r\n"


@contextmanager
def slow_server(
    first: bytes, drip: bytes = b"", tls: ssl.SSLContext | None = None
) -> Iterator[int]:
    """Yields the port of a server that sends first, then drip every 50 ms,
    until the client hangs up. With tls it does so after a real handshake."""
    stopped = threading.Event()

    def answer(client: socket.socket) -> None:
        try:
            if tls is not None:
                client = tls.wrap_socket(client, server_side=True)
            with client:
                client.sendall(first)
                while not stopped.wait(0.05):
                    client.sendall(drip)
        except OSError:
            pass  # the client hung up

    def accept() -> None:
        while True:
            try:
                client, _ = listener.accept()
            except OSError:
                return  # closed
            threading.Thread(target=answer, args=(client,), daemon=True).start()

    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(None)
        threading.Thread(target=accept, daemon=True).start()
        try:
            yield listener.getsockname()[1]
        finally:
            stopped.set()
            try:
                listener.shutdown(socket.SHUT_RDWR)  # wakes accept()
            except OSError:
                pass
