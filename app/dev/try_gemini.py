"""Dev only: make ONE real Gemini call through the gateway and print the masked reply.

    python -m app.dev.try_gemini <file>

This uses your API key and quota.
"""

import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv

from app.dev.payload_viewer import SAMPLE_INSTRUCTIONS
from app.llm.client import LeakBlocked, LLMError, MaskedLLMClient
from app.llm.gemini_backend import GeminiBackend
from app.masking.store import MappingStore


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m app.dev.try_gemini <file>")
    text = Path(sys.argv[1]).read_text(encoding="utf-8")
    load_dotenv()
    try:
        with tempfile.TemporaryDirectory() as folder:
            gateway = MaskedLLMClient(GeminiBackend(), MappingStore(Path(folder) / "try.db"))
            print(gateway.complete("try", SAMPLE_INSTRUCTIONS, text))
    except (LLMError, LeakBlocked) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
