"""Request construction and sending.

``RequestBuilder`` takes a :class:`RequestTemplate` plus an already transformed
Payload and produces an exact wire request. It never invokes transform rules.
"""

from __future__ import annotations

import copy
import json
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, unquote_plus, urlsplit, urlunsplit

import httpx

from config.settings import Settings
from core.encoder import encode_form_component, encode_uri_component
from core.response import response_from_httpx
from models.request import (
    BodyType,
    InjectionLocation,
    KeyValue,
    RequestTemplate,
)
from models.result import ResponseData

_HEADER_TOKEN_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")


class RequestBuildError(ValueError):
    """The request template or injection point cannot be prepared."""


class RequestSendError(RuntimeError):
    """The request was built but the HTTP transaction failed."""


@dataclass(frozen=True)
class PreparedRequest:
    method: str
    url: str
    headers: tuple[tuple[str, str], ...]
    content: bytes
    preview: str
    encoding_notes: tuple[str, ...] = ()
    has_body: bool = True

    def to_httpx_request(self) -> httpx.Request:
        return httpx.Request(
            self.method,
            self.url,
            headers=list(self.headers),
            content=self.content if self.has_body else None,
        )

    @property
    def body_text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def header(self, name: str) -> str | None:
        wanted = name.lower()
        for key, value in self.headers:
            if key.lower() == wanted:
                return value
        return None


@dataclass(frozen=True)
class RawParts:
    method: str
    target: str
    version: str
    headers: tuple[tuple[str, str], ...]
    body: str


def parse_raw_request(text: str) -> RawParts:
    """Parse an HTTP/1.x request using ``\\n`` line endings.

    Only the request line, headers and body are needed; header names are kept
    as-is and duplicate headers are preserved.
    """

    if not isinstance(text, str) or not text.strip():
        raise RequestBuildError("Raw HTTP 请求为空")
    separator = re.search(r"\r?\n\r?\n", text)
    if separator is None:
        raise RequestBuildError(
            "Raw HTTP 请求缺少请求头与正文之间的空行（必须有一个空行）"
        )
    # Normalize only the request line/header section for parsing. The body is
    # kept byte-for-byte as pasted (apart from the eventual UTF-8 encode), so
    # CRLF bodies such as raw multipart or JSON whitespace are preserved.
    head = text[: separator.start()].replace("\r\n", "\n").replace("\r", "\n")
    body = text[separator.end() :]
    lines = head.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        raise RequestBuildError("Raw HTTP 请求缺少请求行")

    request_line = lines[0].strip()
    parts = request_line.split()
    if len(parts) != 3:
        raise RequestBuildError(
            "Raw HTTP 请求行必须类似: POST /search HTTP/1.1"
        )
    method, target, version = parts
    if not version.upper().startswith("HTTP/"):
        raise RequestBuildError(f"无效的 HTTP 版本: {version}")

    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        if not line.strip():
            continue
        if ":" not in line:
            raise RequestBuildError(f"无效的请求头行: {line!r}")
        name, value = line.split(":", 1)
        name = name.strip()
        if not name or not _HEADER_TOKEN_RE.match(name):
            raise RequestBuildError(f"无效的请求头名称: {name!r}")
        headers.append((name, value.strip()))
    return RawParts(
        method=method.upper(),
        target=target,
        version=version,
        headers=tuple(headers),
        body=body,
    )


def split_url_query(url: str) -> tuple[str, list[KeyValue]]:
    """Split a URL's query into decoded KeyValue pairs for editing.

    This helper is for the editor/CLI. The request builder still understands a
    URL that already contains a query string.
    """

    parts = urlsplit(url)
    params = [
        KeyValue(name=name, value=value)
        for name, value in parse_qsl(parts.query, keep_blank_values=True)
    ]
    base = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return base, params


def parse_json_path(path: str) -> list[str | int]:
    """Parse a JSON injection path like ``user.name`` or ``items[0].id``."""

    if not path:
        raise RequestBuildError("JSON 注入路径不能为空")
    tokens: list[str | int] = []
    # First token is always a top-level key.
    if path[0] in ".[":
        raise RequestBuildError(f"无效的 JSON 路径: {path!r}")
    cursor = 0
    while cursor < len(path) and path[cursor] not in ".[":
        cursor += 1
    tokens.append(path[:cursor])
    while cursor < len(path):
        char = path[cursor]
        if char == ".":
            cursor += 1
            start = cursor
            while cursor < len(path) and path[cursor] not in ".[":
                cursor += 1
            if start == cursor:
                raise RequestBuildError(f"无效的 JSON 路径: {path!r}")
            tokens.append(path[start:cursor])
        elif char == "[":
            close = path.find("]", cursor + 1)
            if close == -1:
                raise RequestBuildError(f"JSON 路径的方括号未闭合: {path!r}")
            inner = path[cursor + 1 : close]
            if not inner.isdigit():
                raise RequestBuildError(
                    f"JSON 列表索引必须是非负整数: {path!r}"
                )
            tokens.append(int(inner))
            cursor = close + 1
        else:
            raise RequestBuildError(f"无效的 JSON 路径: {path!r}")
    return tokens


def get_json_at_path(container: Any, tokens: list[str | int]) -> Any:
    """Read a value at a parsed JSON path, raising a helpful error if absent."""

    current = container
    walked: list[str | int] = []
    for token in tokens:
        walked.append(token)
        if isinstance(token, str):
            if not isinstance(current, dict) or token not in current:
                rendered = ".".join(str(item) for item in walked)
                raise RequestBuildError(f"JSON 注入路径不存在: {rendered}")
            current = current[token]
        else:
            if not isinstance(current, list):
                raise RequestBuildError("JSON 注入路径中的数组索引指向了非数组节点")
            if token < 0 or token >= len(current):
                raise RequestBuildError(f"JSON 注入路径的数组索引越界: {token}")
            current = current[token]
    return current


def set_json_at_path(container: Any, tokens: list[str | int], value: Any) -> None:
    head, *rest = tokens
    if isinstance(head, str):
        if not isinstance(container, dict):
            raise RequestBuildError(
                f"JSON 注入路径的父节点不是对象，无法设置字段 {head!r}"
            )
        if not rest:
            container[head] = value
            return
        if head not in container:
            raise RequestBuildError(f"JSON 注入路径中不存在字段 {head!r}")
        set_json_at_path(container[head], rest, value)
        return
    if not isinstance(container, list):
        raise RequestBuildError("JSON 注入路径的父节点不是数组")
    if head < 0 or head >= len(container):
        raise RequestBuildError(f"JSON 注入路径的数组索引越界: {head}")
    if not rest:
        container[head] = value
        return
    set_json_at_path(container[head], rest, value)


def _find_header(headers: dict[str, str], name: str) -> tuple[str | None, str | None]:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return key, value
    return None, None


def _set_header(headers: dict[str, str], name: str, value: str) -> None:
    existing, _ = _find_header(headers, name)
    if existing is not None:
        headers[existing] = value
    else:
        headers[name] = value


def _remove_header(headers: dict[str, str], name: str) -> bool:
    existing, _ = _find_header(headers, name)
    if existing is None:
        return False
    del headers[existing]
    return True


def _require_content_type(headers: dict[str, str], expected: str) -> None:
    _, value = _find_header(headers, "content-type")
    if value is None:
        _set_header(headers, "Content-Type", expected)
        return
    media = value.split(";", 1)[0].strip().lower()
    if media != expected:
        raise RequestBuildError(
            f"Content-Type 为 {value!r}，与请求体类型不匹配（需要 {expected}）"
        )


def _merge_cookies(headers: dict[str, str], cookies: dict[str, str]) -> None:
    if not cookies:
        return
    new_cookie = "; ".join(f"{name}={value}" for name, value in cookies.items())
    existing_key, existing_value = _find_header(headers, "cookie")
    if existing_key is not None:
        old = (existing_value or "").strip().rstrip(";")
        headers[existing_key] = f"{old}; {new_cookie}" if old else new_cookie
    else:
        headers["Cookie"] = new_cookie


def _preview_text(request: httpx.Request) -> str:
    target = request.url.raw_path.decode("ascii", errors="replace") or "/"
    lines = [f"{request.method} {target} HTTP/1.1"]
    lines.extend(f"{name}: {value}" for name, value in request.headers.multi_items())
    preview = "\n".join(lines)
    if request.content:
        preview += "\n\n" + request.content.decode("utf-8", errors="replace")
    return preview


def _finalize(
    *,
    method: str,
    url: str,
    headers: dict[str, str] | list[tuple[str, str]],
    content: bytes,
    has_body: bool,
    notes: list[str],
) -> PreparedRequest:
    try:
        request = httpx.Request(
            method,
            url,
            headers=headers,
            content=content if has_body else None,
        )
    except (httpx.InvalidURL, httpx.LocalProtocolError, ValueError) as exc:
        raise RequestBuildError(f"无法构造 HTTP 请求: {exc}") from exc

    try:
        prepared_content = request.content
    except Exception as exc:  # noqa: BLE001
        raise RequestBuildError(f"无法读取请求体: {exc}") from exc

    return PreparedRequest(
        method=request.method,
        url=str(request.url),
        headers=tuple(request.headers.multi_items()),
        content=prepared_content,
        preview=_preview_text(request),
        encoding_notes=tuple(notes),
        has_body=has_body,
    )


class RequestBuilder:
    """Build a final request by inserting one final Payload."""

    def build(self, template: RequestTemplate, final_payload: str) -> PreparedRequest:
        if template.is_raw:
            return self._build_raw(template, final_payload)
        return self._build_structured(template, final_payload)

    # ------------------------------------------------------------------ raw
    def _build_raw(self, template: RequestTemplate, final_payload: str) -> PreparedRequest:
        raw = template.raw_request or ""
        injection = template.injection
        if injection.location != InjectionLocation.RAW_MARKER:
            raise RequestBuildError(
                "Raw HTTP 请求的注入位置必须是 RAW_MARKER（使用注入标记）"
            )
        marker = injection.marker or "{{INJECT}}"
        if not marker:
            raise RequestBuildError("Raw HTTP 注入标记不能为空")
        if marker not in raw:
            raise RequestBuildError(
                f"Raw HTTP 请求中未找到注入标记 {marker!r}；"
                "请把标记放到希望替换的位置，例如 id={marker}"
            )

        original_parts = parse_raw_request(raw)
        for name, value in original_parts.headers:
            if name.lower() == "host" and marker in value:
                raise RequestBuildError(
                    "Raw HTTP 注入标记不能放在 Host 请求头中，以免改变连接目标"
                )

        final_text = raw.replace(marker, final_payload)
        parts = parse_raw_request(final_text)
        host_header = next(
            (value for name, value in parts.headers if name.lower() == "host"), ""
        )

        target_is_absolute = parts.target.lower().startswith(("http://", "https://"))
        scheme = template.raw_scheme.lower()
        if target_is_absolute:
            url = parts.target
        else:
            if not host_header:
                raise RequestBuildError("Raw HTTP 请求需要 Host 请求头")
            if scheme not in {"http", "https"}:
                raise RequestBuildError("Raw HTTP 的 scheme 只能是 http 或 https")
            target = parts.target
            if not target.startswith("/"):
                target = "/" + target
            url = f"{scheme}://{host_header}{target}"

        # Content-Length is recomputed by httpx after replacement.
        headers = [
            (name, value)
            for name, value in parts.headers
            if name.lower() != "content-length"
        ]
        body = parts.body.encode("utf-8")
        notes = [
            f"Raw HTTP：使用注入标记 {marker} 替换 Payload，支持任意请求体。",
            "Content-Length 按替换后的正文字节数重新计算。",
            "Raw 请求正文不做额外传输编码；请求行中的目标 URL 由 httpx 规范化。",
        ]
        if not target_is_absolute:
            notes.append(
                f"相对请求行使用 scheme: {scheme}；"
                "若目标为明文 HTTP，请选择 http（CLI 使用 --scheme http），避免 TLS 握手错误。"
            )
        if original_parts.version.upper() != "HTTP/1.1":
            notes.append(
                f"原始请求行为 {original_parts.version}；httpx 实际以 HTTP/1.1 发送。"
            )
        return _finalize(
            method=parts.method,
            url=url,
            headers=headers,
            content=body,
            has_body=bool(parts.body),
            notes=notes,
        )

    # ------------------------------------------------------------- structured
    def _build_structured(self, template: RequestTemplate, final_payload: str) -> PreparedRequest:
        parts = urlsplit(template.url)
        if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
            raise RequestBuildError(
                "URL 必须是带 http:// 或 https:// 的完整地址"
            )

        injection = template.injection
        mismatch = {
            InjectionLocation.FORM: (BodyType.FORM, "form"),
            InjectionLocation.JSON: (BodyType.JSON, "json"),
            InjectionLocation.MULTIPART: (BodyType.MULTIPART, "multipart"),
        }
        if injection.location in mismatch:
            expected, label = mismatch[injection.location]
            if template.body_type != expected:
                raise RequestBuildError(
                    f"注入位置为 {label}，但请求体类型不是 {label}"
                )
        if injection.location == InjectionLocation.RAW_MARKER:
            raise RequestBuildError("结构化请求不支持 raw_marker 注入位置")

        headers = dict(template.headers)
        _merge_cookies(headers, template.cookies)
        if _remove_header(headers, "content-length"):
            notes_cl = ["已移除模板中的 Content-Length，由 httpx 按最终正文重新计算。"]
        else:
            notes_cl = []

        # Query string ------------------------------------------------
        override_names = {param.name for param in template.params}
        existing_pairs = parts.query.split("&") if parts.query else []
        kept_pairs: list[str] = []
        url_injection_found = False
        for raw_pair in existing_pairs:
            raw_name = raw_pair.split("=", 1)[0]
            decoded_name = unquote_plus(raw_name)
            if decoded_name in override_names:
                continue
            if (
                injection.location == InjectionLocation.URL_PARAM
                and not url_injection_found
                and decoded_name == injection.name
            ):
                raw_pair = f"{raw_name}={encode_uri_component(final_payload)}"
                url_injection_found = True
            kept_pairs.append(raw_pair)

        encoded_template_params: list[str] = []
        for param in template.params:
            if (
                injection.location == InjectionLocation.URL_PARAM
                and param.name == injection.name
            ):
                if not url_injection_found:
                    encoded_template_params.append(
                        f"{encode_uri_component(param.name)}="
                        f"{encode_uri_component(final_payload)}"
                    )
                    url_injection_found = True
                else:
                    # A duplicated target in template.params: replace only its
                    # first occurrence, preserve the rest.
                    encoded_template_params.append(
                        f"{encode_uri_component(param.name)}="
                        f"{encode_uri_component(param.value)}"
                    )
            else:
                encoded_template_params.append(
                    f"{encode_uri_component(param.name)}="
                    f"{encode_uri_component(param.value)}"
                )
        kept_pairs.extend(encoded_template_params)

        if injection.location == InjectionLocation.URL_PARAM and not url_injection_found:
            raise RequestBuildError(
                f"找不到 URL 参数 {injection.name!r}，无法注入"
            )

        query = "&".join(kept_pairs)
        final_url = urlunsplit(
            (parts.scheme, parts.netloc, parts.path, query, "")
        )

        notes: list[str] = []
        if parts.fragment:
            notes.append("URL 的 #fragment 不会发送到服务器，已移除。")
        if injection.location == InjectionLocation.URL_PARAM:
            notes.append(
                "URL 查询参数传输编码：保留已有合法 %XX 转义，其余不安全字符编码一次。"
            )
        if override_names:
            notes.append("模板参数按名称覆盖 URL 中同名查询参数。")

        # Body ---------------------------------------------------------
        content = b""
        has_body = False
        if template.body_type == BodyType.NONE:
            pass
        elif template.body_type == BodyType.FORM:
            _require_content_type(headers, "application/x-www-form-urlencoded")
            found = False
            encoded_fields: list[str] = []
            for field in template.form_fields:
                value = field.value
                if (
                    injection.location == InjectionLocation.FORM
                    and not found
                    and field.name == injection.name
                ):
                    value = final_payload
                    found = True
                encoded_fields.append(
                    f"{encode_form_component(field.name)}="
                    f"{encode_form_component(value)}"
                )
            if injection.location == InjectionLocation.FORM and not found:
                raise RequestBuildError(
                    f"找不到表单字段 {injection.name!r}，无法注入"
                )
            content = "&".join(encoded_fields).encode("utf-8")
            has_body = True
            notes.append(
                "表单传输编码：application/x-www-form-urlencoded，"
                "保留已有合法 %XX 转义。"
            )
        elif template.body_type == BodyType.JSON:
            _require_content_type(headers, "application/json")
            payload_json = copy.deepcopy(template.json_body)
            if injection.location == InjectionLocation.JSON:
                tokens = parse_json_path(injection.name)
                try:
                    set_json_at_path(payload_json, tokens, final_payload)
                except RequestBuildError:
                    raise
            content = json.dumps(
                payload_json, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            has_body = True
            notes.append(
                "JSON 传输编码：由 json.dumps 完成字符串转义，非 ASCII 字符以 UTF-8 输出。"
            )
        elif template.body_type == BodyType.MULTIPART:
            content, boundary = self._build_multipart(
                template, final_payload, injection, headers
            )
            has_body = True
            notes.append(
                f"Multipart 传输编码：使用新生成 boundary {boundary}，文本字段按原字符发送。"
            )

        if notes_cl:
            notes = notes_cl + notes
        return _finalize(
            method=template.method.value,
            url=final_url,
            headers=headers,
            content=content,
            has_body=has_body,
            notes=notes,
        )

    @staticmethod
    def _escape_multipart_name(name: str) -> str:
        return name.replace("\\", "\\\\").replace('"', '\\"')

    def _build_multipart(
        self,
        template: RequestTemplate,
        final_payload: str,
        injection: Any,
        headers: dict[str, str],
    ) -> tuple[bytes, str]:
        boundary = f"----ManualSQLi{secrets.token_hex(16)}"
        _, existing_type = _find_header(headers, "content-type")
        if existing_type is not None:
            media = existing_type.split(";", 1)[0].strip().lower()
            if media != "multipart/form-data":
                raise RequestBuildError(
                    f"Content-Type 为 {existing_type!r}，与 multipart 请求体不匹配"
                )
        _set_header(
            headers,
            "Content-Type",
            f"multipart/form-data; boundary={boundary}",
        )

        found = False
        chunks: list[bytes] = []
        for field in template.multipart_fields:
            value = field.value
            if (
                injection.location == InjectionLocation.MULTIPART
                and not found
                and field.name == injection.name
            ):
                value = final_payload
                found = True
            name = self._escape_multipart_name(field.name)
            chunks.append(
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n'
                f"\r\n"
                f"{value}\r\n".encode("utf-8")
            )
        if injection.location == InjectionLocation.MULTIPART and not found:
            raise RequestBuildError(
                f"找不到 multipart 字段 {injection.name!r}，无法注入"
            )
        chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
        return b"".join(chunks), boundary


class HttpSender:
    """Send a prepared request through httpx and return a normalized response."""

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self.settings = settings
        self.transport = transport

    def _new_client(self) -> httpx.Client:
        kwargs: dict[str, Any] = {
            "timeout": self.settings.timeout,
            "verify": self.settings.verify_tls,
            "follow_redirects": self.settings.follow_redirects,
        }
        if self.settings.proxy:
            kwargs["proxy"] = self.settings.proxy
        if self.transport is not None:
            kwargs["transport"] = self.transport
        return httpx.Client(**kwargs)

    def send(
        self,
        prepared: PreparedRequest,
        *,
        client: httpx.Client | None = None,
        timeout: float | None = None,
    ) -> ResponseData:
        request = prepared.to_httpx_request()
        if timeout is not None:
            request.extensions["timeout"] = {
                "connect": timeout,
                "read": timeout,
                "write": timeout,
                "pool": timeout,
            }
        start = time.perf_counter()
        try:
            if client is not None:
                response = client.send(request)
            else:
                with self._new_client() as local_client:
                    response = local_client.send(request)
        except httpx.HTTPError as exc:
            raise RequestSendError(f"HTTP 请求失败: {exc}") from exc
        elapsed_ms = (time.perf_counter() - start) * 1000
        return response_from_httpx(
            response,
            elapsed_ms=elapsed_ms,
            max_bytes=self.settings.max_response_bytes,
        )
