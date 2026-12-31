"""Try again when an AI call fails for a reason that may pass.

This sits under MaskedLLMClient, so masking and the leak check have already happened.
A blocked call never gets here, so it is never retried.
"""

import random
import time
from collections.abc import Callable
from typing import Any

from app.llm.client import Backend, EmbedPayload, LLMError, Payload

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4
FIRST_WAIT = 2.0  # seconds, doubled after each attempt
MAX_TOTAL = 90.0  # start no attempt after this many seconds, counting slow calls too


def is_temporary(error: LLMError) -> bool:
    """A 400, 401 or 403 would only fail again, so those are not temporary."""
    return error.no_answer or error.status in RETRY_STATUSES


class RetryingBackend:
    def __init__(
        self,
        backend: Backend,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        """Tests replace sleep and clock, so they do not really wait."""
        self._backend = backend
        self._sleep = sleep
        self._clock = clock
        self.model_id = backend.model_id
        self.embed_model_id = backend.embed_model_id

    def complete(self, payload: Payload) -> str:
        return self._run(lambda: self._backend.complete(payload))

    def embed(self, payload: EmbedPayload) -> list[list[float]]:
        return self._run(lambda: self._backend.embed(payload))

    def _run(self, call: Callable[[], Any]) -> Any:
        deadline = self._clock() + MAX_TOTAL
        wait = FIRST_WAIT
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return call()
            except LLMError as error:
                failure = error
            if attempt == MAX_ATTEMPTS or not is_temporary(failure):
                break
            # Never come back sooner than the server asked. The random part stops
            # several clients from all coming back at the same moment.
            pause = max(wait, failure.retry_after or 0) + random.uniform(0, wait / 4)
            if self._clock() + pause > deadline:
                break  # waiting less than the server asked would only fail again
            self._sleep(pause)
            wait *= 2
        raise failure
