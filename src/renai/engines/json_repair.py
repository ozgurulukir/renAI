"""Pure repairs for the JSON payloads LLMs return.

These functions have no engine or network state, so prompt/JSON behavior can be
changed and tested without constructing an ``LLMEngine``.
"""

import json
import re
from typing import Any


def strip_trailing_commas(content: str) -> str:
    """Remove trailing commas before ``}`` or ``]`` outside JSON string literals."""
    out: list[str] = []
    in_string = False
    escaped = False
    n = len(content)
    i = 0
    while i < n:
        ch = content[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < n and content[j] in " \t\r\n":
                j += 1
            if j < n and content[j] in "}]":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def try_repair_json(content: str) -> str | None:
    """Attempt local string repairs for common LLM JSON syntax errors."""
    repaired = strip_trailing_commas(content)
    start = repaired.find("{")
    end = repaired.rfind("}")
    if start != -1 and end != -1 and end > start:
        return repaired[start : end + 1]
    return None


def parse_json_content(content: str) -> dict[str, Any] | None:
    """Clean markdown formatting and parse JSON content, repairing if needed."""
    content = content.strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\n?|```$", "", content, flags=re.MULTILINE).strip()

    try:
        return json.loads(content)
    except json.JSONDecodeError:
        repaired = try_repair_json(content)
        if repaired:
            try:
                return json.loads(repaired)
            except json.JSONDecodeError:
                pass
        return None
