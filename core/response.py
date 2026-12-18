"""Response conversion, formatting, search and diff helpers."""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

import httpx

from models.result import ResponseData

_CANDIDATE_ENCODINGS = ("utf-8", "gb18030", "latin-1")


def _decode_bytes(raw: bytes, encoding: str | None) -> str:
    candidates: list[str] = []
    if encoding:
        candidates.append(encoding)
    candidates.extend(_CANDIDATE_ENCODINGS)
    for candidate in candidates:
        try:
            return raw.decode(candidate, errors="replace")
        except LookupError:
            continue
    return raw.decode("utf-8", errors="replace")


def response_from_httpx(
    response: httpx.Response,
    *,
    elapsed_ms: float,
    max_bytes: int,
) -> ResponseData:
    body_bytes = response.content
    total_length = len(body_bytes)
    truncated = max_bytes > 0 and total_length > max_bytes
    shown = body_bytes[: max(0, max_bytes)] if truncated else body_bytes
    body = _decode_bytes(shown, response.encoding)
    content_type = response.headers.get("content-type")
    return ResponseData(
        status_code=response.status_code,
        reason_phrase=response.reason_phrase or "",
        elapsed_ms=round(elapsed_ms, 2),
        headers=list(response.headers.multi_items()),
        body=body,
        length=total_length,
        content_type=content_type,
        url=str(response.url),
        method=response.request.method,
        truncated=truncated,
    )


def _looks_json(content_type: str | None, body: str) -> bool:
    if content_type:
        media = content_type.split(";", 1)[0].strip().lower()
        if media == "application/json" or media.endswith("+json"):
            return True
    stripped = body.lstrip()
    return stripped.startswith("{") or stripped.startswith("[")


def format_json(body: str) -> tuple[str, bool]:
    try:
        value = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        return body, False
    return json.dumps(value, ensure_ascii=False, indent=2), True


class _PrettyHTML(HTMLParser):
    """Small best-effort HTML pretty-printer based on the standard library.

    It does not build a DOM or validate HTML. It indents block elements, keeps
    inline elements together, and leaves script/style/pre content untouched
    apart from the surrounding block.
    """

    BLOCK = {
        "html",
        "head",
        "body",
        "title",
        "meta",
        "link",
        "div",
        "p",
        "section",
        "article",
        "header",
        "footer",
        "nav",
        "main",
        "aside",
        "ul",
        "ol",
        "li",
        "dl",
        "dt",
        "dd",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "td",
        "th",
        "caption",
        "form",
        "fieldset",
        "legend",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "pre",
        "script",
        "style",
        "br",
        "hr",
    }
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    RAW = {"script", "style", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.lines: list[str] = []
        self.current: list[str] = []
        self.depth = 0
        self.raw_stack: list[str] = []

    def _flush(self) -> None:
        text = "".join(self.current).strip()
        if text:
            self.lines.append("  " * self.depth + text)
        self.current = []

    def _flush_inline(self) -> None:
        # Called before emitting a block tag; whatever accumulates on the
        # current line is a complete inline line.
        self._flush()

    def _emit_block(self, text: str, *, indent_before: int | None = None) -> None:
        self._flush_inline()
        if indent_before is not None:
            self.depth = max(0, self.depth - indent_before)
        self.lines.append("  " * self.depth + text)

    def handle_decl(self, decl: str) -> None:
        self._emit_block(f"<!{decl}>")

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        raw = self.get_starttag_text() or f"<{tag}>"
        if self.raw_stack:
            self.current.append(raw)
            return
        if tag in self.BLOCK:
            self._flush_inline()
            self.lines.append("  " * self.depth + raw)
            if tag not in self.VOID:
                self.depth += 1
                if tag in self.RAW:
                    self.raw_stack.append(tag)
            return
        self.current.append(raw)
        if tag in self.VOID and tag not in self.BLOCK:
            # Inline void tags stay on the current line.
            return

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        raw = self.get_starttag_text() or f"<{tag}/>"
        if self.raw_stack:
            self.current.append(raw)
            return
        if tag in self.BLOCK:
            self._emit_block(raw)
        else:
            self.current.append(raw)

    def handle_endtag(self, tag: str) -> None:
        if self.raw_stack:
            self.current.append(f"</{tag}>")
            if self.raw_stack and tag == self.raw_stack[-1]:
                self._flush_inline()
                self.raw_stack.pop()
                self.depth = max(0, self.depth - 1)
            return
        if tag in self.BLOCK:
            text = "".join(self.current).strip()
            if text:
                self.lines.append("  " * self.depth + text)
                self.current = []
            self.depth = max(0, self.depth - 1)
            self.lines.append("  " * self.depth + f"</{tag}>")
            return
        self.current.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self.raw_stack:
            self.current.append(data)
            return
        # Outside script/style/pre collapse HTML whitespace so indentation is
        # readable. Entity references are handled separately.
        self.current.append(re.sub(r"\s+", " ", data))

    def handle_entityref(self, name: str) -> None:
        self.current.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.current.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        comment = f"<!--{data}-->"
        if self.raw_stack:
            self.current.append(comment)
        else:
            self._emit_block(comment)


def format_html(body: str) -> tuple[str, bool]:
    try:
        parser = _PrettyHTML()
        parser.feed(body)
        parser.close()
        parser._flush()
        formatted = "\n".join(parser.lines).strip()
    except Exception:  # noqa: BLE001 - formatting is best-effort
        return body, False
    return (formatted or body), bool(formatted)


def format_response_body(response: ResponseData) -> tuple[str, str | None]:
    """Return ``(formatted_body, pygments_lexer)`` for UI display."""

    content_type = response.content_type or ""
    media = content_type.split(";", 1)[0].strip().lower()
    if media == "text/html" or media == "application/xhtml+xml":
        formatted, ok = format_html(response.body)
        return (formatted if ok else response.body), "html"
    if _looks_json(content_type, response.body):
        formatted, ok = format_json(response.body)
        if ok:
            return formatted, "json"
    return response.body, None


@dataclass(frozen=True)
class SearchHit:
    line_number: int
    line: str
    before: tuple[str, ...] = ()
    after: tuple[str, ...] = ()


def search_body(
    body: str,
    query: str,
    *,
    case_sensitive: bool = False,
    context: int = 1,
    max_hits: int = 500,
) -> list[SearchHit]:
    if not query:
        return []
    lines = body.splitlines()
    needle = query if case_sensitive else query.casefold()
    hits: list[SearchHit] = []
    for index, line in enumerate(lines):
        haystack = line if case_sensitive else line.casefold()
        if needle not in haystack:
            continue
        before = tuple(
            lines[max(0, index - context) : index] if context > 0 else ()
        )
        after = tuple(
            lines[index + 1 : index + 1 + context] if context > 0 else ()
        )
        hits.append(
            SearchHit(
                line_number=index + 1,
                line=line,
                before=before,
                after=after,
            )
        )
        if len(hits) >= max_hits:
            break
    return hits


def unified_body_diff(
    left: str,
    right: str,
    *,
    left_label: str = "A",
    right_label: str = "B",
    context: int = 3,
) -> str:
    diff = difflib.unified_diff(
        left.splitlines(),
        right.splitlines(),
        fromfile=left_label,
        tofile=right_label,
        lineterm="",
        n=context,
    )
    return "\n".join(diff)
