"""Local text extraction for Markdown, plain text, source code, and PDFs (via pypdf)."""

from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".md",
        ".markdown",
        ".txt",
        ".py",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".dart",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".csv",
        ".rst",
        ".html",
        ".htm",
        ".sh",
        ".sql",
        ".pdf",
    }
)


def extract_text(filename: str, raw_bytes: bytes) -> str:
    """Extract UTF-8 text from Markdown/text/code files or PDFs via pypdf."""
    if Path(filename).suffix.lower() == ".pdf":
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages: list[str] = []
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append(f"[Page {idx}]\n{text}")
        if not pages:
            raise ValueError(f"PDF '{filename}' yielded no extractable text.")
        return "\n\n".join(pages)

    return raw_bytes.decode("utf-8", errors="replace")
