"""Send payloads to Gemini. This is the only file that may import google.genai.

Never call this directly: it sends whatever it is given. Use MaskedLLMClient.
"""

import os
from collections.abc import Callable
from typing import Any

from google import genai
from google.genai import types

from app.llm.client import LLMError, Payload

DEFAULT_EMBED_MODEL = "gemini-embedding-2"
TIMEOUT_MS = 60_000


def required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise LLMError(f"{name} is not set.")
    return value


class GeminiBackend:
    def __init__(self, base_url: str | None = None):
        """base_url lets tests use a local server instead of Google."""
        self._model = required_env("GEMINI_MODEL")
        self._embed_model = os.environ.get("GEMINI_EMBED_MODEL") or DEFAULT_EMBED_MODEL
        # Keep the client on self. A temporary one can be closed during a call.
        self._client = genai.Client(
            api_key=required_env("GEMINI_API_KEY"),
            http_options=types.HttpOptions(base_url=base_url, timeout=TIMEOUT_MS),
        )

    def complete(self, payload: Payload) -> str:
        def call() -> str | None:
            config = types.GenerateContentConfig(system_instruction=payload.instructions or None)
            if payload.response_schema is not None:
                config.response_mime_type = "application/json"
                config.response_json_schema = payload.response_schema
            return self._client.models.generate_content(
                model=self._model, contents=payload.text, config=config
            ).text

        reply = self._run(call)
        if not reply:
            raise LLMError("Gemini returned no text.")
        return reply

    def embed(self, payload: Payload) -> list[float]:
        def call() -> list[float] | None:
            response = self._client.models.embed_content(
                model=self._embed_model, contents=payload.text
            )
            return response.embeddings[0].values if response.embeddings else None

        values = self._run(call)
        if not values:
            raise LLMError("Gemini returned no embedding.")
        return values

    @staticmethod
    def _run(call: Callable[[], Any]) -> Any:
        """Make one attempt. Google's errors can repeat our text, so drop them."""
        try:
            return call()
        except Exception as error:
            code = getattr(error, "code", None)
            status = code if isinstance(code, int) else None
            reason = f"status {status}" if status is not None else type(error).__name__
        # Raised outside "except" so the original error is not attached to ours.
        raise LLMError(f"Gemini call failed ({reason}).", status)
