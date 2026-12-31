"""Measure the AI against the answer keys: python -m app.eval [--fresh]

This uses your API key and quota. It prints the number of calls first.
"""

import argparse
import sys

from dotenv import load_dotenv

from app.eval.runner import run
from app.llm.client import AINotSetUp
from app.llm.gemini_backend import GeminiBackend


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.eval", description=__doc__)
    parser.add_argument(
        "--fresh", action="store_true", help="delete the saved answers and ask the AI everything again"
    )
    options = parser.parse_args()
    load_dotenv()
    try:
        backend = GeminiBackend()
    except AINotSetUp as error:
        sys.exit(str(error))  # names the setting, never its value
    if not run(backend, fresh=options.fresh):
        sys.exit(1)


if __name__ == "__main__":
    main()
