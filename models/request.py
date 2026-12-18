"""HTTP request models for ManualSQLi."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class HttpMethod(str, Enum):
    GET = "GET"
    POST = "POST"
    PUT = "PUT"
    PATCH = "PATCH"
    DELETE = "DELETE"


class BodyType(str, Enum):
    NONE = "none"
    FORM = "form"
    JSON = "json"
    MULTIPART = "multipart"


class InjectionLocation(str, Enum):
    URL_PARAM = "url_param"
    FORM = "form"
    JSON = "json"
    MULTIPART = "multipart"
    RAW_MARKER = "raw_marker"


class KeyValue(BaseModel):
    """An ordered name/value pair.

    Lists are used instead of dictionaries so duplicate keys and ordering are
    preserved for query strings and form bodies.
    """

    name: str
    value: str = ""


class InjectionPoint(BaseModel):
    location: InjectionLocation = InjectionLocation.URL_PARAM
    # Parameter name for structured requests. JSON supports dotted paths and
    # integer indexes, for example "user.name" or "items[0].id".
    name: str = "id"
    # Only used for raw HTTP requests.
    marker: str = "{{INJECT}}"


class RequestTemplate(BaseModel):
    """A request template independent from payload transformation.

    The original value of the injected parameter is part of the template; it is
    replaced only in a prepared copy. The template itself is never mutated by
    payload processing.
    """

    model_config = ConfigDict(use_enum_values=False)

    method: HttpMethod = HttpMethod.GET
    url: str = ""
    params: list[KeyValue] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    cookies: dict[str, str] = Field(default_factory=dict)

    body_type: BodyType = BodyType.NONE
    form_fields: list[KeyValue] = Field(default_factory=list)
    json_body: dict[str, Any] = Field(default_factory=dict)
    multipart_fields: list[KeyValue] = Field(default_factory=list)

    # When present this template is a raw HTTP/1.1 request instead of a
    # structured request. The injection point must be RAW_MARKER.
    raw_request: str | None = None
    raw_scheme: str = "https"

    injection: InjectionPoint = Field(default_factory=InjectionPoint)

    @property
    def is_raw(self) -> bool:
        return self.raw_request is not None

    def copy(self) -> "RequestTemplate":
        return self.model_copy(deep=True)
