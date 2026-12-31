"""What answers a question by UDP, without a network: stands in for ask_the_network."""

from types import ModuleType

import pytest

from ledfx.errors import Unavailable
from ledfx.finding import NETWORK_NOT_SEARCHED
from ledfx.udp_search import AnswersGoElsewhere, OnAnswer, Question


class FakeUdpNetwork:
    """The packets that come after each question, and the address each is from."""

    def __init__(self) -> None:
        self.answers: list[tuple[bytes, str]] = []
        self.taken_ports: set[int] = set()  # which another program uses
        self.has_failed = False
        self.asked: list[tuple[Question, int | None]] = []  # and from which port
        self.counted: list[bool] = []  # whether each packet counted as an answer

    def install(self, monkeypatch: pytest.MonkeyPatch, *modules: ModuleType) -> None:
        """Make these modules ask here."""
        for module in modules:
            monkeypatch.setattr(module, "ask_the_network", self._ask)

    async def _ask(
        self,
        question: Question,
        seconds: float,
        on_answer: OnAnswer,
        from_port: int | None = None,
    ) -> None:
        self.asked.append((question, from_port))
        if self.has_failed:
            raise Unavailable(
                "Searching the network",
                "Network is unreachable",
                told=NETWORK_NOT_SEARCHED,
            )
        if from_port in self.taken_ports:
            raise AnswersGoElsewhere(
                "Searching the network",
                "another program uses the port",
                told=NETWORK_NOT_SEARCHED,
            )
        for data, sender in self.answers:
            self.counted.append(await on_answer(data, sender))
