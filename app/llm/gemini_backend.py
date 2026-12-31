"""Send payloads to Gemini. This is the only file that may import google.genai.

Never call this directly: it sends whatever it is given. Use MaskedLLMClient.
"""

import os
import re
from collections.abc import Callable
from typing import Any

import httpx2
from google import genai
from google.genai import types

from app.llm.client import AINotSetUp, EmbedPayload, LLMError, Payload

DEFAULT_EMBED_MODEL = "gemini-embedding-2"
# The smallest size Google recommends. The default, 3072, would make the cache four times larger.
EMBED_SIZE = 768
TIMEOUT_MS = 60_000


def required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise AINotSetUp(f"{name} is not set.")
    return value


def embed_model_name() -> str:
    return os.environ.get("GEMINI_EMBED_MODEL") or DEFAULT_EMBED_MODEL


def suggested_wait(error: Exception) -> float | None:
    """Return the seconds Google asked us to wait, from the reply body or its header."""
    details = getattr(error, "details", None)
    body = details.get("error") if isinstance(details, dict) else None
    items = body.get("details") if isinstance(body, dict) else None
    waits = [i.get("retryDelay") for i in items or [] if isinstance(i, dict)]
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    for value in (*waits, headers.get("Retry-After")):
        # "34.5s" in the body, "34" in the header. A header with a date is ignored.
        if match := re.fullmatch(r"(\d+(?:\.\d+)?)s?", str(value)):
            return float(match[1])
    return None


class GeminiBackend:
    def __init__(self, base_url: str | None = None):
        """base_url lets tests use a local server instead of Google."""
        self.model_id = required_env("GEMINI_MODEL")
        self.embed_model_id = embed_model_name()
        # Keep the client on self. A temporary one can be closed during a call.
        self._client = genai.Client(
            api_key=required_env("GEMINI_API_KEY"),
            http_options=types.HttpOptions(
                base_url=base_url,
                timeout=TIMEOUT_MS,
                # One attempt. RetryingBackend is the only place that retries.
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def complete(self, payload: Payload) -> str:
        def call() -> str | None:
            config = types.GenerateContentConfig(system_instruction=payload.instructions or None)
            if payload.response_schema is not None:
                config.response_mime_type = "application/json"
                config.response_json_schema = payload.response_schema
            return self._client.models.generate_content(
                model=self.model_id, contents=payload.text, config=config
            ).text

        reply = self._run(call)
        if not reply:
            raise LLMError("Gemini returned no text.")
        return reply

    def embed(self, payload: EmbedPayload) -> list[list[float]]:
        """One request for all texts. MaskedLLMClient checks the number of results."""
        # Each text needs its own Content object. For a plain list of strings,
        # gemini-embedding-2 returns one single embedding of all texts together.
        contents = [
            types.Content(parts=[types.Part.from_text(text=payload.task + text)])
            for text in payload.texts
        ]

        def call() -> list[list[float]]:
            response = self._client.models.embed_content(
                model=self.embed_model_id,
                contents=contents,
                config=types.EmbedContentConfig(output_dimensionality=EMBED_SIZE),
            )
            return [e.values or [] for e in response.embeddings or []]

        return self._run(call)

    @staticmethod
    def _run(call: Callable[[], Any]) -> Any:
        """Make one attempt. Google's errors can repeat our text, so drop them."""
        try:
            return call()
        except Exception as error:
            code = getattr(error, "code", None)
            status = code if isinstance(code, int) else None
            reason = f"status {status}" if status is not None else type(error).__name__
            # Google's library uses httpx2. This covers timeouts and connection errors.
            no_answer = isinstance(error, httpx2.TransportError)
            wait = suggested_wait(error)
        # Raised outside "except" so the original error is not attached to ours.
        raise LLMError(f"Gemini call failed ({reason}).", status, no_answer, wait)
