"""Start the API on this computer only: python -m app.api"""

import os

import uvicorn
from dotenv import load_dotenv

from app.api.app import create_app
from app.llm.client import AINotSetUp, Backend, Payload
from app.llm.gemini_backend import GeminiBackend
from app.llm.retry import RetryingBackend


class NoBackend:
    """Used if a setting is missing, so documents can still be uploaded and read."""

    def __init__(self) -> None:
        # The real model name if there is one, so saved AI answers can still be used.
        self.model_id = os.environ.get("GEMINI_MODEL") or "not set up"

    def complete(self, payload: Payload) -> str:
        raise AINotSetUp("The AI is not set up.")

    def embed(self, payload: Payload) -> list[float]:
        raise AINotSetUp("The AI is not set up.")


def make_backend() -> Backend:
    try:
        return RetryingBackend(GeminiBackend())
    except AINotSetUp as error:
        print(f"Starting without the AI: {error}")  # names the setting, never its value
        return NoBackend()


def main() -> None:
    load_dotenv()
    # No access log: it prints URLs, and someone could type a name into one.
    uvicorn.run(create_app(make_backend()), host="127.0.0.1", port=8000, access_log=False)


if __name__ == "__main__":
    main()
