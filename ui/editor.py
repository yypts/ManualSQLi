"""Interactive request-template wizard and small request-editing helpers."""

from __future__ import annotations

import copy
import json
import re
from urllib.parse import urlsplit

from rich.prompt import Prompt

from core.request import (
    RequestBuildError,
    get_json_at_path,
    parse_json_path,
    parse_raw_request,
    set_json_at_path,
    split_url_query,
)
from models.request import (
    BodyType,
    HttpMethod,
    InjectionLocation,
    InjectionPoint,
    KeyValue,
    RequestTemplate,
)

from .console import console
from .display import show_error, show_warning

HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
TERMINATOR = "###END###"


def parse_header_line(line: str) -> tuple[str, str]:
    if ":" not in line:
        raise ValueError("请求头格式应为 Name: value")
    name, value = line.split(":", 1)
    name = name.strip()
    if not name or not HEADER_NAME_RE.match(name):
        raise ValueError(f"无效的请求头名称: {name!r}")
    return name, value.strip()


def set_header(headers: dict[str, str], name: str, value: str) -> None:
    existing = next((key for key in headers if key.lower() == name.lower()), None)
    if existing is not None and existing != name:
        del headers[existing]
    headers[name] = value


def parse_cookie_line(line: str) -> tuple[str, str]:
    if "=" not in line:
        raise ValueError("Cookie 格式应为 name=value")
    name, value = line.split("=", 1)
    name = name.strip()
    if not name:
        raise ValueError("Cookie 名称不能为空")
    return name, value


def parse_field_line(line: str) -> KeyValue:
    if "=" not in line:
        raise ValueError("字段格式应为 name=value")
    name, value = line.split("=", 1)
    name = name.strip()
    if not name:
        raise ValueError("字段名称不能为空")
    return KeyValue(name=name, value=value)


def _ask_method(default: str) -> HttpMethod:
    choices = [method.value for method in HttpMethod]
    while True:
        answer = Prompt.ask("HTTP 方法", choices=choices, default=default).upper()
        if answer in choices:
            return HttpMethod(answer)


def _ask_url() -> str:
    while True:
        answer = Prompt.ask(
            "URL（包含 http:// 或 https://）", default="", show_default=False
        ).strip()
        if not answer:
            show_error("URL 不能为空")
            continue
        parts = urlsplit(answer)
        if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
            show_error("URL 必须包含 http:// 或 https:// 和主机名")
            continue
        return answer


def _ask_headers() -> dict[str, str]:
    console.print(
        "附加请求头（每行一个，例如 Cookie: a=1 或 Authorization: Bearer ...；"
        "直接回车结束）"
    )
    headers: dict[str, str] = {}
    while True:
        line = console.input("[dim]header> [/dim]")
        if not line.strip():
            return headers
        try:
            name, value = parse_header_line(line)
        except ValueError as exc:
            show_error(str(exc))
            continue
        set_header(headers, name, value)


def _read_multiline(label: str) -> str:
    console.print(label)
    console.print(
        f"   每行原样保留；单独一行输入 {TERMINATOR} 结束（空行会保留）。",
        style="dim",
    )
    lines: list[str] = []
    while True:
        line = console.input("[dim]... [/dim]")
        if line.strip() == TERMINATOR:
            break
        lines.append(line)
    return "\n".join(lines)


def _ask_fields() -> list[KeyValue]:
    console.print(
        "字段（每行一个 name=value，例如 id=1；直接回车结束）"
    )
    fields: list[KeyValue] = []
    while True:
        line = console.input("[dim]field> [/dim]")
        if not line.strip():
            return fields
        try:
            fields.append(parse_field_line(line))
        except ValueError as exc:
            show_error(str(exc))


def _ask_name(prompt_text: str, default: str = "id") -> str:
    while True:
        answer = Prompt.ask(prompt_text, default=default).strip()
        if answer:
            return answer
        show_error("不能为空")


def _ask_value(prompt_text: str = "注入参数的原始值", default: str = "1") -> str:
    return Prompt.ask(prompt_text, default=default).strip()


def _ensure_param(fields: list[KeyValue], name: str) -> None:
    if not any(field.name == name for field in fields):
        value = _ask_value()
        fields.append(KeyValue(name=name, value=value))


class RequestWizard:
    """Guided creation of a request template. No request is sent."""

    def run(self) -> RequestTemplate:
        console.print("\n[bold cyan]新建请求模板[/bold cyan]")
        console.print("选择注入位置类型:")
        console.print("  1. URL 查询参数 (GET/POST/... 均可)")
        console.print("  2. 表单 application/x-www-form-urlencoded")
        console.print("  3. JSON (application/json)")
        console.print("  4. Multipart (multipart/form-data，文本字段)")
        console.print("  5. Raw HTTP（在原始请求中使用注入标记）")
        choice = Prompt.ask("注入位置", choices=["1", "2", "3", "4", "5"], default="1")
        if choice == "1":
            return self._url_param()
        if choice == "2":
            return self._form()
        if choice == "3":
            return self._json()
        if choice == "4":
            return self._multipart()
        return self._raw()

    def _url_param(self) -> RequestTemplate:
        console.print("\n[bold]URL 查询参数注入[/bold]")
        method = _ask_method("GET")
        url = _ask_url()
        base_url, params = split_url_query(url)
        default_name = params[0].name if params else "id"
        name = _ask_name("要注入的 URL 参数名", default_name)
        if not any(param.name == name for param in params):
            value = _ask_value()
            params.append(KeyValue(name=name, value=value))
        headers = _ask_headers()
        return RequestTemplate(
            method=method,
            url=base_url,
            params=params,
            headers=headers,
            injection=InjectionPoint(
                location=InjectionLocation.URL_PARAM, name=name
            ),
        )

    def _form(self) -> RequestTemplate:
        console.print("\n[bold]application/x-www-form-urlencoded 表单注入[/bold]")
        method = _ask_method("POST")
        url = _ask_url()
        base_url, params = split_url_query(url)
        fields = _ask_fields()
        default_name = fields[0].name if fields else "id"
        name = _ask_name("要注入的表单字段", default_name)
        _ensure_param(fields, name)
        headers = _ask_headers()
        return RequestTemplate(
            method=method,
            url=base_url,
            params=params,
            headers=headers,
            body_type=BodyType.FORM,
            form_fields=fields,
            injection=InjectionPoint(location=InjectionLocation.FORM, name=name),
        )

    def _json(self) -> RequestTemplate:
        console.print("\n[bold]application/json 注入[/bold]")
        method = _ask_method("POST")
        url = _ask_url()
        base_url, params = split_url_query(url)
        while True:
            body_text = _read_multiline(
                "JSON 正文（可以留空；留空表示 {}）"
            ).strip()
            if not body_text:
                body_text = "{}"
            try:
                body = json.loads(body_text)
            except json.JSONDecodeError as exc:
                show_error(f"JSON 解析失败: {exc}")
                continue
            if not isinstance(body, dict):
                show_error("JSON 正文必须是对象（{...}），不能是数组或标量")
                continue
            break

        default_path = next(iter(body), "id")
        while True:
            path = _ask_name("要注入的 JSON 路径（如 user.name 或 items[0].id）", default_path)
            try:
                tokens = parse_json_path(path)
            except RequestBuildError as exc:
                show_error(str(exc))
                continue
            try:
                get_json_at_path(body, tokens)
                break
            except RequestBuildError:
                # The builder can create a missing leaf inside an existing
                # object. Probe with a copy so an invalid intermediate path is
                # still reported before asking for an original value.
                candidate = copy.deepcopy(body)
                try:
                    set_json_at_path(candidate, tokens, "1")
                except RequestBuildError as exc:
                    show_error(str(exc))
                    continue
                value = _ask_value("该 JSON 字段的原始值", "1")
                set_json_at_path(body, tokens, value)
                break
        headers = _ask_headers()
        return RequestTemplate(
            method=method,
            url=base_url,
            params=params,
            headers=headers,
            body_type=BodyType.JSON,
            json_body=body,
            injection=InjectionPoint(location=InjectionLocation.JSON, name=path),
        )

    def _multipart(self) -> RequestTemplate:
        console.print("\n[bold]multipart/form-data 注入[/bold]")
        method = _ask_method("POST")
        url = _ask_url()
        base_url, params = split_url_query(url)
        fields = _ask_fields()
        default_name = fields[0].name if fields else "id"
        name = _ask_name("要注入的 multipart 文本字段", default_name)
        _ensure_param(fields, name)
        headers = _ask_headers()
        return RequestTemplate(
            method=method,
            url=base_url,
            params=params,
            headers=headers,
            body_type=BodyType.MULTIPART,
            multipart_fields=fields,
            injection=InjectionPoint(
                location=InjectionLocation.MULTIPART, name=name
            ),
        )

    def _raw(self) -> RequestTemplate:
        console.print("\n[bold]Raw HTTP 注入[/bold]")
        show_warning(
            "Raw 请求不会做额外的 URL/表单传输编码；请在希望替换的位置写标记，"
            "例如 id={{INJECT}}。"
        )
        marker = Prompt.ask("注入标记", default="{{INJECT}}").strip()
        if not marker:
            show_error("注入标记不能为空")
            return self._raw()
        scheme = Prompt.ask(
            "相对请求行使用的 scheme", choices=["http", "https"], default="https"
        )
        while True:
            raw = _read_multiline(
                "粘贴完整 HTTP 请求（请求行、请求头、空行、正文；"
                "单独一行 ###END### 结束）"
            )
            if marker not in raw:
                show_error(
                    f"Raw 请求中必须包含注入标记 {marker!r}；请重新粘贴"
                )
                continue
            try:
                parts = parse_raw_request(raw)
            except RequestBuildError as exc:
                show_error(str(exc))
                continue
            if not parts.target.lower().startswith(("http://", "https://")):
                host = next(
                    (value for name, value in parts.headers if name.lower() == "host"),
                    "",
                )
                if not host:
                    show_error("相对请求行需要 Host 请求头")
                    continue
            if any(
                name.lower() == "host" and marker in value
                for name, value in parts.headers
            ):
                show_error("注入标记不能放在 Host 请求头中")
                continue
            break
        method = (
            HttpMethod(parts.method)
            if parts.method in {item.value for item in HttpMethod}
            else HttpMethod.GET
        )
        return RequestTemplate(
            method=method,
            raw_request=raw,
            raw_scheme=scheme,
            injection=InjectionPoint(
                location=InjectionLocation.RAW_MARKER,
                name="raw",
                marker=marker,
            ),
        )
