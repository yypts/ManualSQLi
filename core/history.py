"""SQLite-backed request/response history with sensitive-header redaction."""

from __future__ import annotations

import copy
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from config.settings import Settings
from core.payload import PayloadTrace
from core.request import PreparedRequest
from models.request import RequestTemplate
from models.result import ResponseData

REDACTED = "***REDACTED***"
# Cookie and Authorization are the documented defaults; API-key style headers
# are included because they carry the same kind of secret.
SENSITIVE_HEADERS = {
    "cookie",
    "set-cookie",
    "authorization",
    "proxy-authorization",
    "x-api-key",
    "x-auth-token",
}


class HistorySummary(BaseModel):
    id: int
    created_at: str
    method: str
    url: str
    status_code: int
    elapsed_ms: float
    original_payload: str
    final_payload: str
    redacted: bool = False


class HistoryEntry(BaseModel):
    id: int
    created_at: str
    method: str
    url: str
    status_code: int
    elapsed_ms: float
    original_payload: str
    final_payload: str
    trace: dict[str, Any] = Field(default_factory=dict)
    request: dict[str, Any] = Field(default_factory=dict)
    wire: dict[str, Any] = Field(default_factory=dict)
    response: dict[str, Any] = Field(default_factory=dict)
    redacted: bool = False
    request_redacted: bool = False
    response_redacted: bool = False

    def request_template(self) -> RequestTemplate:
        return RequestTemplate.model_validate(self.request)

    def response_data(self) -> ResponseData:
        return ResponseData.model_validate(self.response)


def redact_header_pairs(
    headers: list[tuple[str, str]] | list[list[str]] | dict[str, str],
) -> Any:
    """Return headers with secret values masked. Preserves input container shape."""

    if isinstance(headers, dict):
        result: dict[str, str] = {}
        for name, value in headers.items():
            result[name] = REDACTED if name.lower() in SENSITIVE_HEADERS else value
        return result
    result_list: list[list[str]] = []
    for name, value in headers:
        result_list.append([name, REDACTED if str(name).lower() in SENSITIVE_HEADERS else value])
    return result_list


def _header_pair_list(headers: Any) -> list[list[str]]:
    pairs: list[list[str]] = []
    if isinstance(headers, dict):
        for name, value in headers.items():
            pairs.append([str(name), str(value)])
    else:
        for item in headers or []:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                pairs.append([str(item[0]), str(item[1])])
    return pairs


def redact_raw_http(text: str) -> str:
    """Mask sensitive header values in a raw HTTP request without touching body."""

    lines = text.splitlines(keepends=True)
    output: list[str] = []
    in_headers = True
    for index, line in enumerate(lines):
        if not in_headers:
            output.append(line)
            continue
        if index > 0 and line.strip() == "":
            in_headers = False
            output.append(line)
            continue
        if index == 0 or ":" not in line:
            output.append(line)
            continue
        name, _, remainder = line.partition(":")
        if name.strip().lower() in SENSITIVE_HEADERS:
            newline = ""
            if remainder.endswith("\r\n"):
                newline = "\r\n"
            elif remainder.endswith("\n"):
                newline = "\n"
            elif line.endswith("\r"):
                newline = "\r"
            output.append(f"{name}: {REDACTED}{newline}")
        else:
            output.append(line)
    return "".join(output)


def _template_has_sensitive(data: dict[str, Any]) -> bool:
    headers = data.get("headers") or {}
    if any(str(name).lower() in SENSITIVE_HEADERS for name in headers):
        return True
    if data.get("cookies"):
        return True
    raw = data.get("raw_request")
    if isinstance(raw, str):
        for line in raw.splitlines():
            if line.strip() == "":
                break
            name, sep, _ = line.partition(":")
            if sep and name.strip().lower() in SENSITIVE_HEADERS:
                return True
    return False


def _response_has_sensitive(data: dict[str, Any]) -> bool:
    for item in _header_pair_list(data.get("headers") or []):
        if item[0].lower() in SENSITIVE_HEADERS:
            return True
    return False


def _redact_template_data(data: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(data)
    result["headers"] = {
        name: REDACTED if str(name).lower() in SENSITIVE_HEADERS else value
        for name, value in (result.get("headers") or {}).items()
    }
    if result.get("cookies"):
        result["cookies"] = {name: REDACTED for name in result["cookies"]}
    raw = result.get("raw_request")
    if isinstance(raw, str):
        result["raw_request"] = redact_raw_http(raw)
    return result


class HistoryStore:
    def __init__(self, settings: Settings, db_path: str | Path | None = None) -> None:
        self.settings = settings
        self.db_path = (
            Path(db_path).expanduser()
            if db_path is not None
            else settings.history_path()
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    method TEXT NOT NULL,
                    url TEXT NOT NULL,
                    status_code INTEGER NOT NULL,
                    elapsed_ms REAL NOT NULL,
                    original_payload TEXT NOT NULL,
                    final_payload TEXT NOT NULL,
                    trace_json TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    wire_json TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    redacted INTEGER NOT NULL DEFAULT 0,
                    request_redacted INTEGER NOT NULL DEFAULT 0,
                    response_redacted INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            existing_columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(history)").fetchall()
            }
            for column in ("request_redacted", "response_redacted"):
                if column not in existing_columns:
                    conn.execute(
                        f"ALTER TABLE history ADD COLUMN {column} "
                        "INTEGER NOT NULL DEFAULT 0"
                    )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_history_created_at "
                "ON history(created_at DESC)"
            )

    def save(
        self,
        *,
        trace: PayloadTrace,
        template: RequestTemplate,
        prepared: PreparedRequest,
        response: ResponseData,
    ) -> int:
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        store_sensitive = self.settings.store_sensitive_history

        trace_data = trace.to_dict()
        request_data = template.model_dump(mode="json")
        wire_data: dict[str, Any] = {
            "method": prepared.method,
            "url": prepared.url,
            "headers": _header_pair_list(prepared.headers),
            "body": prepared.body_text,
            "has_body": prepared.has_body,
            "encoding_notes": list(prepared.encoding_notes),
        }
        response_data = response.model_dump(mode="json")

        wire_has_sensitive = any(
            item[0].lower() in SENSITIVE_HEADERS
            for item in _header_pair_list(wire_data["headers"])
        )
        if not store_sensitive:
            redacted_request = bool(
                _template_has_sensitive(request_data) or wire_has_sensitive
            )
            redacted_response = _response_has_sensitive(response_data)
            request_data = _redact_template_data(request_data)
            wire_data["headers"] = redact_header_pairs(wire_data["headers"])
            response_data["headers"] = redact_header_pairs(
                response_data.get("headers") or []
            )
        else:
            redacted_request = False
            redacted_response = False
        redacted = bool(redacted_request or redacted_response)

        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO history (
                    created_at, method, url, status_code, elapsed_ms,
                    original_payload, final_payload, trace_json,
                    request_json, wire_json, response_json, redacted,
                    request_redacted, response_redacted
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    prepared.method,
                    prepared.url,
                    response.status_code,
                    response.elapsed_ms,
                    trace.original,
                    trace.final,
                    json.dumps(trace_data, ensure_ascii=False),
                    json.dumps(request_data, ensure_ascii=False),
                    json.dumps(wire_data, ensure_ascii=False),
                    json.dumps(response_data, ensure_ascii=False),
                    1 if redacted else 0,
                    1 if redacted_request else 0,
                    1 if redacted_response else 0,
                ),
            )
            return int(cursor.lastrowid)

    def get(self, history_id: int) -> HistoryEntry | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM history WHERE id = ?", (history_id,)
            ).fetchone()
        if row is None:
            return None
        return HistoryEntry(
            id=row["id"],
            created_at=row["created_at"],
            method=row["method"],
            url=row["url"],
            status_code=row["status_code"],
            elapsed_ms=row["elapsed_ms"],
            original_payload=row["original_payload"],
            final_payload=row["final_payload"],
            trace=json.loads(row["trace_json"]),
            request=json.loads(row["request_json"]),
            wire=json.loads(row["wire_json"]),
            response=json.loads(row["response_json"]),
            redacted=bool(row["redacted"]),
            request_redacted=bool(row["request_redacted"]),
            response_redacted=bool(row["response_redacted"]),
        )

    def list(
        self, *, limit: int = 20, offset: int = 0
    ) -> list[HistorySummary]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, created_at, method, url, status_code, elapsed_ms,
                       original_payload, final_payload, redacted
                FROM history
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [
            HistorySummary(
                id=row["id"],
                created_at=row["created_at"],
                method=row["method"],
                url=row["url"],
                status_code=row["status_code"],
                elapsed_ms=row["elapsed_ms"],
                original_payload=row["original_payload"],
                final_payload=row["final_payload"],
                redacted=bool(row["redacted"]),
            )
            for row in rows
        ]

    def delete(self, history_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM history WHERE id = ?", (history_id,)
            )
            return cursor.rowcount > 0

    def clear(self) -> int:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM history")
            return cursor.rowcount

    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM history").fetchone()
        return int(row["n"]) if row else 0
