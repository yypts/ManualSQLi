"""Result models shared by the sender, UI and history store."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ResponseData(BaseModel):
    status_code: int
    reason_phrase: str = ""
    elapsed_ms: float
    headers: list[tuple[str, str]] = Field(default_factory=list)
    body: str = ""
    length: int = 0
    content_type: str | None = None
    url: str = ""
    method: str = ""
    truncated: bool = False

    def header(self, name: str) -> str | None:
        wanted = name.lower()
        for key, value in self.headers:
            if key.lower() == wanted:
                return value
        return None
