"""An offline backend for tests and dev tools. It records what it receives."""

from collections.abc import Iterable

from app.llm.client import Payload


class FakeBackend:
    def __init__(self, replies: Iterable[str] = (), embedding: Iterable[float] = (0.1, 0.2, 0.3)):
        self._replies = list(replies)
        self._embedding = list(embedding)
        self.received: list[Payload] = []

    def complete(self, payload: Payload) -> str:
        self.received.append(payload)
        return self._replies.pop(0) if self._replies else "fake reply"

    def embed(self, payload: Payload) -> list[float]:
        self.received.append(payload)
        return list(self._embedding)
