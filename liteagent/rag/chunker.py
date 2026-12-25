"""Overlapping text chunker (~600 tokens, 15% overlap) with citation metadata."""

from __future__ import annotations

import re
from typing import Any

_HEADER_RE = re.compile(r"^\s{0,3}(#{1,6}\s+.+|\[Page\s+\d+\])\s*$")


def _wrap_long_lines(raw_lines: list[str], max_chars: int) -> list[str]:
    """Split lines exceeding max_chars on word boundaries without cutting mid-word."""
    out: list[str] = []
    for line in raw_lines:
        if len(line) <= max_chars:
            out.append(line)
            continue
        rem = line
        while len(rem) > max_chars:
            cut = rem.rfind(" ", 0, max_chars + 1)
            if cut <= 0:
                cut = max_chars
            out.append(rem[:cut].rstrip())
            rem = rem[cut:].lstrip()
        if rem:
            out.append(rem)
    return out


def chunk_text(
    source_path: str,
    text: str,
    chunk_size_chars: int = 2400,
    overlap_ratio: float = 0.15,
) -> list[dict[str, Any]]:
    """Split text into overlapping chunks preserving line numbers and section headers."""
    lines = _wrap_long_lines(text.splitlines(), max(200, chunk_size_chars))
    if not lines:
        return []

    overlap_chars = int(chunk_size_chars * overlap_ratio)
    chunks: list[dict[str, Any]] = []
    start_idx = 0

    while start_idx < len(lines):
        header = ""
        for probe in range(start_idx, -1, -1):
            m = _HEADER_RE.match(lines[probe])
            if m:
                header = m.group(1).strip()
                break

        cur_chars = 0
        end_idx = start_idx
        while end_idx < len(lines):
            line = lines[end_idx]
            if not header:
                m = _HEADER_RE.match(line)
                if m:
                    header = m.group(1).strip()
            line_len = len(line) + 1
            if end_idx > start_idx and cur_chars + line_len > chunk_size_chars:
                break
            cur_chars += line_len
            end_idx += 1

        body = "\n".join(lines[start_idx:end_idx]).strip()
        if body:
            meta: dict[str, Any] = {
                "source_path": source_path,
                "start_line": start_idx + 1,
                "end_line": end_idx,
            }
            if header:
                meta["section_header"] = header
            chunks.append({"text": body, "metadata": meta})

        if end_idx >= len(lines):
            break

        acc = 0
        nxt = end_idx
        while nxt > start_idx + 1 and acc < overlap_chars:
            nxt -= 1
            acc += len(lines[nxt]) + 1
        start_idx = max(start_idx + 1, nxt)

    return chunks
