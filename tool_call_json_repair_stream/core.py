"""Deterministic lexical repair for truncated and slightly malformed JSON tool-call streams."""
import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


class JsonRepairError(ValueError):
    """Raised when input cannot be repaired into valid JSON."""


@dataclass(frozen=True)
class RepairResult:
    """Result of repairing a partial or slightly malformed JSON string."""

    raw_text: str
    repaired_text: str
    parsed: Any
    is_complete: bool
    completion_state: str  # "complete" | "repaired_partial" | "empty"
    open_containers: int
    repairs_applied: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "raw_text": self.raw_text,
            "repaired_text": self.repaired_text,
            "parsed": self.parsed,
            "is_complete": self.is_complete,
            "completion_state": self.completion_state,
            "open_containers": self.open_containers,
            "repairs_applied": list(self.repairs_applied),
        }


def _normalize_single_quotes(text: str) -> Tuple[str, bool]:
    """Convert single-quoted JSON strings to double-quoted strings outside double-quoted strings."""
    out: List[str] = []
    i = 0
    n = len(text)
    in_double = False
    in_single = False
    escaped = False
    changed = False

    while i < n:
        ch = text[i]
        if escaped:
            out.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\":
            out.append(ch)
            escaped = True
            i += 1
            continue
        if in_double:
            out.append(ch)
            if ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                out.append('"')
                in_single = False
                changed = True
            elif ch == '"':
                out.append('\\"')
                changed = True
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_double = True
                out.append(ch)
            elif ch == "'":
                in_single = True
                out.append('"')
                changed = True
            else:
                out.append(ch)
        i += 1
    return "".join(out), changed


def _strip_trailing_commas(text: str) -> Tuple[str, bool]:
    """Remove trailing commas immediately preceding `}` or `]` outside strings."""
    out: List[str] = []
    in_str = False
    escaped = False
    changed = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if escaped:
            out.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\" and in_str:
            out.append(ch)
            escaped = True
            i += 1
            continue
        if ch == '"':
            in_str = not in_str
            out.append(ch)
            i += 1
            continue
        if not in_str and ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                changed = True
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out), changed


def _scan_state(text: str) -> Tuple[bool, bool, List[str], int]:
    """Return (in_string, trailing_escape, container_stack, last_non_ws_idx)."""
    in_str = False
    escaped = False
    stack: List[str] = []
    last_non_ws = -1
    for idx, ch in enumerate(text):
        if ch not in " \t\r\n":
            last_non_ws = idx
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_str:
            escaped = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if not in_str:
            if ch in "{[":
                stack.append(ch)
            elif ch == "}" and stack and stack[-1] == "{":
                stack.pop()
            elif ch == "]" and stack and stack[-1] == "[":
                stack.pop()
    return in_str, escaped, stack, last_non_ws


def _complete_incomplete_unicode_escape(buf: str) -> Tuple[str, bool]:
    """Strip incomplete \\uXXXX tail inside an open string."""
    # Check up to last 5 chars for \u followed by <4 hex digits
    idx = buf.rfind("\\u")
    if idx != -1 and len(buf) - idx < 6:
        tail = buf[idx + 2 :]
        if all(c in "0123456789abcdefABCDEF" for c in tail):
            return buf[:idx], True
    return buf, False


def repair_partial_json(raw_text: str) -> RepairResult:
    """Repair truncated or slightly malformed JSON tool-call text deterministically."""
    if not isinstance(raw_text, str):
        raise JsonRepairError("raw_text must be a string")

    stripped = raw_text.strip()
    if not stripped:
        return RepairResult(
            raw_text=raw_text,
            repaired_text="{}",
            parsed={},
            is_complete=False,
            completion_state="empty",
            open_containers=0,
            repairs_applied=("EMPTY_DEFAULT_OBJECT",),
        )

    # Fast path: already valid JSON
    try:
        parsed = json.loads(stripped)
        return RepairResult(
            raw_text=raw_text,
            repaired_text=stripped,
            parsed=parsed,
            is_complete=True,
            completion_state="complete",
            open_containers=0,
            repairs_applied=(),
        )
    except json.JSONDecodeError:
        pass

    repairs: List[str] = []
    work, sq_changed = _normalize_single_quotes(stripped)
    if sq_changed:
        repairs.append("NORMALIZE_SINGLE_QUOTES")

    work, comma_changed = _strip_trailing_commas(work)
    if comma_changed:
        repairs.append("STRIP_TRAILING_COMMAS")

    in_str, trailing_esc, stack, _ = _scan_state(work)
    if in_str:
        if trailing_esc:
            work = work[:-1]
            repairs.append("DROP_DANGLING_ESCAPE")
        work, u_stripped = _complete_incomplete_unicode_escape(work)
        if u_stripped:
            repairs.append("DROP_INCOMPLETE_UNICODE_ESCAPE")
        work += '"'
        repairs.append("CLOSE_STRING")

    # Trim dangling tokens outside strings (trailing comma, trailing colon, partial literal)
    in_str, _, stack, _ = _scan_state(work)
    work_r = work.rstrip()
    if work_r.endswith(","):
        work_r = work_r[:-1].rstrip()
        repairs.append("DROP_TRAILING_COMMA")
    elif work_r.endswith(":"):
        work_r = work_r + " null"
        repairs.append("FILL_NULL_VALUE")

    # Handle dangling key in an object (e.g. `{"a": 1, "b"`)
    in_str, _, stack, _ = _scan_state(work_r)
    if stack and stack[-1] == "{":
        # Check if last token before end is a string key without `: value`
        try:
            json.loads(work_r + "}")
        except json.JSONDecodeError:
            # Try appending `: null` first, or drop partial primitive literal
            for suffix, tag in ((": null", "FILL_KEY_NULL"),):
                candidate = work_r + suffix + "".join("}" if c == "{" else "]" for c in reversed(stack))
                try:
                    parsed = json.loads(candidate)
                    repairs.append(tag)
                    repairs.append("CLOSE_CONTAINERS")
                    return RepairResult(
                        raw_text=raw_text,
                        repaired_text=candidate,
                        parsed=parsed,
                        is_complete=False,
                        completion_state="repaired_partial",
                        open_containers=len(stack),
                        repairs_applied=tuple(repairs),
                    )
                except json.JSONDecodeError:
                    pass

    # Handle truncated literals like `tru`, `fal`, `nul`, `-`, `1.`
    for partial, completed in (("tru", "true"), ("tr", "true"), ("t", "true"), ("fal", "false"), ("fa", "false"), ("f", "false"), ("nul", "null"), ("nu", "null"), ("n", "null")):
        if work_r.endswith(partial) and (len(work_r) == len(partial) or work_r[-len(partial) - 1] in "[:, \t\n"):
            work_r = work_r[: -len(partial)] + completed
            repairs.append("COMPLETE_LITERAL")
            break

    if not work_r.endswith(("true", "false")) and work_r.endswith((".", "-", "e", "E", "+")):
        if len(work_r) == 1 or work_r[-2].isdigit() or work_r[-2] in "[:, \t\n":
            work_r = work_r.rstrip(".-eE+") or "0"
            if work_r.endswith((":", ",")):
                work_r += " null"
            repairs.append("TRIM_PARTIAL_NUMBER")

    _, _, stack, _ = _scan_state(work_r)
    if stack:
        closers = "".join("}" if c == "{" else "]" for c in reversed(stack))
        work_r += closers
        repairs.append("CLOSE_CONTAINERS")

    try:
        parsed = json.loads(work_r)
    except json.JSONDecodeError as exc:
        raise JsonRepairError(f"Unable to repair JSON fragment: {exc}") from exc

    return RepairResult(
        raw_text=raw_text,
        repaired_text=work_r,
        parsed=parsed,
        is_complete=False,
        completion_state="repaired_partial",
        open_containers=len(stack),
        repairs_applied=tuple(repairs),
    )


class StreamingJsonRepairer:
    """Incremental accumulator for streaming tool-call JSON deltas."""

    def __init__(self) -> None:
        self._chunks: List[str] = []

    def feed(self, delta: str) -> RepairResult:
        if not isinstance(delta, str):
            raise JsonRepairError("delta must be a string")
        self._chunks.append(delta)
        return repair_partial_json("".join(self._chunks))

    def reset(self) -> None:
        self._chunks.clear()
