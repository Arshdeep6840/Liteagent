"""LiteAgent Hub package."""

import os

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")

__version__ = "0.1.0"


def main() -> None:
    """Package CLI entrypoint placeholder for Phase 1."""
    print("LiteAgent Hub initialized.")
