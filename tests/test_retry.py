"""Retries, with a fake clock so nothing really waits."""

import pytest

from app.llm.client import EmbedPayload, LeakBlocked, LLMError, MaskedLLMClient, Payload
from app.llm.fake_backend import FakeBackend
from app.llm.retry import RetryingBackend
from app.masking.store import MappingStore


class FakeTime:
    def __init__(self):
        self.now = 0.0
        self.waits = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


@pytest.fixture
def time():
    return FakeTime()


def fail(status=None, **extra):
    return LLMError("failed", status, **extra)


def retrying(time, *replies):
    backend = FakeBackend(replies)
    return RetryingBackend(backend, time.sleep, time.clock), backend


def test_succeeds_on_the_third_attempt_with_growing_waits(time):
    client, backend = retrying(time, fail(503), fail(429), "ok")
    assert client.complete(Payload("x")) == "ok"
    assert len(backend.received) == 3
    first, second = time.waits
    assert 2 <= first <= 2.5 and 4 <= second <= 5


@pytest.mark.parametrize(
    "error", [*(fail(s) for s in (429, 500, 502, 503, 504)), fail(no_answer=True)], ids=str
)
def test_gives_up_after_four_attempts(time, error):
    client, backend = retrying(time, *[error] * 9)
    with pytest.raises(LLMError) as raised:
        client.complete(Payload("x"))
    assert raised.value is error
    assert len(backend.received) == 4
    assert len(time.waits) == 3


@pytest.mark.parametrize("status", [400, 401, 403, 404, None])
def test_other_errors_are_not_retried(time, status):
    client, backend = retrying(time, fail(status), "ok")
    with pytest.raises(LLMError):
        client.complete(Payload("x"))
    assert len(backend.received) == 1 and time.waits == []


def test_waits_at_least_as_long_as_the_server_asks(time):
    client, _ = retrying(time, fail(429, retry_after=30), fail(429, retry_after=0), "ok")
    assert client.complete(Payload("x")) == "ok"
    assert 30 <= time.waits[0] <= 31
    assert 4 <= time.waits[1] <= 5  # never sooner than our own wait


def test_gives_up_at_once_if_the_server_asks_for_too_long(time):
    client, backend = retrying(time, fail(429, retry_after=3600), "ok")
    with pytest.raises(LLMError):
        client.complete(Payload("x"))
    assert len(backend.received) == 1 and time.waits == []


def test_slow_calls_count_towards_the_total(time):
    class SlowBackend(FakeBackend):
        def complete(self, payload):
            time.now += 60  # a timeout
            return super().complete(payload)

    backend = SlowBackend([fail(no_answer=True)] * 9)
    with pytest.raises(LLMError):
        RetryingBackend(backend, time.sleep, time.clock).complete(Payload("x"))
    assert len(backend.received) == 2


def test_embed_is_retried_too(time):
    class FailsOnce(FakeBackend):
        def embed(self, payload):
            if not self.received:
                self.received.append(payload)
                raise fail(503)
            return super().embed(payload)

    backend = RetryingBackend(FailsOnce(), time.sleep, time.clock)
    assert backend.embed(EmbedPayload(("x",))) == [[0.1, 0.2, 0.3]]
    assert backend.embed_model_id == "fake-embed-model"


def test_a_blocked_call_is_never_sent_or_retried(time, tmp_path):
    client, backend = retrying(time, "ok")
    gateway = MaskedLLMClient(client, MappingStore(tmp_path / "m.db"))
    with pytest.raises(LeakBlocked):
        gateway.complete("d", "Ask Nadia Voss.", "Nadia Voss signed.")
    assert backend.received == [] and time.waits == []
