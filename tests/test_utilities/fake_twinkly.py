"""A Twinkly's HTTP API on 127.0.0.1, and the UDP socket its frames go
through."""

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from typing_extensions import override


class FakeUDPClient:
    """Stands in for a FrameSocket: records the sends and whether it was
    closed."""

    def __init__(self, clients: "FakeUDPClients") -> None:
        self.clients = clients
        self.sent: list[bytes] = []
        self.closed = False

    def send(self, message: bytes) -> int:
        if self.clients.send_error is not None:
            raise self.clients.send_error
        self.sent.append(bytes(message))
        return len(message)

    def close(self) -> None:
        self.closed = True


class FakeUDPClients:
    """Makes FakeUDPClients in place of FrameSockets, and keeps them."""

    def __init__(self) -> None:
        self.made: list[FakeUDPClient] = []
        # Raised by every send from now on, if set.
        self.send_error: OSError | None = None

    def make(self, destination: str) -> FakeUDPClient:
        client = FakeUDPClient(self)
        self.made.append(client)
        return client


class FakeTwinkly:
    """A Twinkly's HTTP API on a free loopback port: the login, the layout
    of a 2 x 2 grid, and the mode. A request to a path in hangs_on is not
    answered for HANG_S. As on the real one, a new login ends the token
    before it, and a request with a token that ended gets HTTP 401."""

    HANG_S = 2.0
    API = "/xled/v1/"
    NEEDS_NO_TOKEN = ("login", "gestalt")

    def __init__(self) -> None:
        self.hangs_on: set[str] = set()
        # The application code of each mode change's reply, by mode: 1000,
        # success, unless given.
        self.mode_codes: dict[str, int] = {}
        self.modes_asked: list[str] = []
        self.mode = "movie"
        # How often it was asked which mode it is in.
        self.mode_reads = 0
        # How many of the next questions for the mode get no answer.
        self.mode_reads_to_miss = 0
        self.gestalt_reads = 0
        # Whether it answers: False for an outage of the network, or while
        # it is without power.
        self.is_reachable = True
        # How many requests it left without an answer for that.
        self.missed_requests = 0
        # A path whose replies say nothing but their code.
        self.leaves_out_the_answer_to: str | None = None
        # Seconds a token lasts, as a login says.
        self.token_lasts_s = 14400
        self.booted_at = time.monotonic()
        # Seconds its answers to gestalt spend on the way.
        self.uptime_arrives_after_s = 0.0
        self._logins = 0
        self._token = ""
        self._closing = threading.Event()
        twinkly = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self._answer(None)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", 0))
                self._answer(json.loads(self.rfile.read(length) or b"{}"))

            def _answer(self, asked: dict[str, str] | None) -> None:
                path = self.path.removeprefix(twinkly.API)
                if path in twinkly.hangs_on:
                    twinkly._closing.wait(twinkly.HANG_S)
                if not twinkly.is_reachable:
                    twinkly.missed_requests += 1
                    self.close_connection = True
                    return
                token = self.headers.get("X-Auth-Token")
                if path == "led/mode" and asked is None and twinkly.mode_reads_to_miss:
                    twinkly.mode_reads_to_miss -= 1
                    # Not a closed connection: aiohttp asks again by itself.
                    status = 503
                    body = b""
                elif path in twinkly.NEEDS_NO_TOKEN or token == twinkly._token:
                    status = 200
                    body = json.dumps(twinkly.reply(path, asked)).encode()
                else:
                    status = 401
                    body = b"Invalid Token"
                if path == "gestalt":
                    twinkly._closing.wait(twinkly.uptime_arrives_after_s)
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # the client gave up waiting

            @override
            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        # Looks often whether to stop: each stop would take half a second.
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.01,))
        self._thread.start()
        self.address = f"127.0.0.1:{self._server.server_port}"

    def reply(self, path: str, asked: dict[str, str] | None) -> dict[str, object]:
        """The reply to a GET (asked is None) or a POST of asked."""
        if path == self.leaves_out_the_answer_to:
            return {"code": 1000}
        if path == "login":
            self._logins += 1
            self._token = base64.b64encode(self._logins.to_bytes(8)).decode()
            return {
                "code": 1000,
                "authentication_token": self._token,
                "challenge-response": "0" * 40,
                "authentication_token_expires_in": self.token_lasts_s,
            }
        if path == "gestalt":
            self.gestalt_reads += 1
            up_for_ms = int((time.monotonic() - self.booted_at) * 1000)
            return {"code": 1000, "number_of_led": 4, "uptime": str(up_for_ms)}
        if path == "led/layout/full":
            corners = [(-1, -1), (1, -1), (-1, 1), (1, 1)]
            return {
                "code": 1000,
                "source": "3d",
                "synthesized": False,
                "coordinates": [{"x": x, "y": y, "z": 0} for x, y in corners],
            }
        if path == "led/mode" and asked is None:
            self.mode_reads += 1
            return {"code": 1000, "mode": self.mode}
        if path == "led/mode" and asked is not None:
            mode = asked["mode"]
            self.modes_asked.append(mode)
            code = self.mode_codes.get(mode, 1000)
            if code == 1000:
                self.mode = mode
            return {"code": code}
        return {"code": 1000}

    def end_the_token(self) -> None:
        """As another app's login does, or its age."""
        self._token = ""

    def play_its_own_effects(self) -> None:
        self.mode = "movie"

    def turn_off(self) -> None:
        self.mode = "off"

    def cut_the_power(self) -> None:
        self.booted_at = time.monotonic()
        self.end_the_token()
        self.play_its_own_effects()

    def stop(self) -> None:
        self._closing.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()
