"""An offline backend for tests and dev tools. It records what it receives.

A reply that is an exception is raised instead, to imitate a failed call.
"""

from collections.abc import Iterable

from app.llm.client import Payload


class FakeBackend:
    def __init__(
        self,
        replies: Iterable[str | Exception] = (),
        embedding: Iterable[float] = (0.1, 0.2, 0.3),
        model_id: str = "fake-model",
    ):
        self._replies = list(replies)
        self._embedding = list(embedding)
        self.model_id = model_id
        self.received: list[Payload] = []

    def complete(self, payload: Payload) -> str:
        self.received.append(payload)
        reply = self._replies.pop(0) if self._replies else "fake reply"
        if isinstance(reply, Exception):
            raise reply
        return reply

    def embed(self, payload: Payload) -> list[float]:
        self.received.append(payload)
        return list(self._embedding)
