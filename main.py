"""ManualSQLi command-line entry point.

Run ``python main.py`` for the guided interactive Repeater, or use one of the
non-sending utility commands (history, transforms, config).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

import typer

from config.settings import (
    Settings,
    SettingsError,
    apply_setting,
    load_settings,
    save_settings,
)
from core.history import HistoryStore
from core.payload import PayloadTrace
from core.request import RequestBuildError, parse_raw_request, split_url_query
from models.request import (
    HttpMethod,
    InjectionPoint,
    RequestTemplate,
)
from transforms import build_builtin_registry
from transforms.custom import CustomLoadReport, create_plugin_scaffold
from ui.console import console
from ui.display import (
    show_catalog,
    show_custom_report,
    show_error,
    show_history,
    show_history_entry,
    show_settings,
    show_warning,
)
from ui.editor import parse_cookie_line, parse_header_line, set_header
from ui.repl import ReplSession

app = typer.Typer(
    no_args_is_help=False,
    add_completion=False,
    help="ManualSQLi：手动 SQL 注入请求测试工具（不自动扫描目标）。",
)
transforms_app = typer.Typer(help="查看、创建和加载 Payload 转换规则。", no_args_is_help=True)
history_app = typer.Typer(help="查看 SQLite 历史记录。", no_args_is_help=True)
config_app = typer.Typer(help="查看和修改运行设置。", no_args_is_help=True)
app.add_typer(transforms_app, name="transforms")
app.add_typer(history_app, name="history")
app.add_typer(config_app, name="config")


# ----------------------------------------------------------------- helpers
def _load_settings_or_exit() -> Settings:
    try:
        return load_settings()
    except SettingsError as exc:
        show_error(str(exc))
        raise typer.Exit(code=1) from exc


def _load_registry(settings: Settings) -> tuple[object, CustomLoadReport]:
    registry = build_builtin_registry()
    report = registry.load_custom(settings.custom_rules_path())
    return registry, report


def _new_history(settings: Settings) -> HistoryStore:
    try:
        return HistoryStore(settings)
    except (OSError, sqlite3.Error) as exc:
        show_error(f"无法打开历史数据库 {settings.history_path()}: {exc}")
        raise typer.Exit(code=1) from exc


def _parse_headers(values: list[str]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in values:
        name, value = parse_header_line(line)
        set_header(headers, name, value)
    return headers


def _parse_cookies(values: list[str]) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for line in values:
        name, value = parse_cookie_line(line)
        cookies[name] = value
    return cookies


def _startup_template(
    *,
    url: Optional[str],
    method: str,
    inject: Optional[str],
    raw_file: Optional[Path],
    marker: str,
    scheme: str,
    headers: list[str],
    cookies: list[str],
) -> RequestTemplate | None:
    if raw_file is not None and url is not None:
        raise ValueError("--url 与 --raw-file 不能同时使用")
    if raw_file is None and url is None:
        return None

    parsed_headers = _parse_headers(headers)
    parsed_cookies = _parse_cookies(cookies)

    if raw_file is not None:
        if parsed_headers or parsed_cookies:
            raise ValueError(
                "Raw HTTP 请求请把 Cookie 等请求头直接写进文件；"
                "不要同时传入 --header/--cookie"
            )
        try:
            with raw_file.open("r", encoding="utf-8", newline="") as handle:
                raw_text = handle.read()
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"无法读取 Raw 请求文件 {raw_file}: {exc}") from exc
        if not raw_text.strip():
            raise ValueError("Raw 请求文件为空")
        if marker not in raw_text:
            raise ValueError(
                f"Raw 请求文件缺少注入标记 {marker!r}；"
                "请把标记放到希望替换的位置，例如 id={{INJECT}}"
            )
        try:
            parts = parse_raw_request(raw_text)
        except RequestBuildError as exc:
            raise ValueError(str(exc)) from exc
        if any(
            name.lower() == "host" and marker in value
            for name, value in parts.headers
        ):
            raise ValueError("Raw HTTP 注入标记不能放在 Host 请求头中")
        normalized_scheme = scheme.lower()
        if normalized_scheme not in {"http", "https"}:
            raise ValueError("--scheme 只能是 http 或 https")
        recognized = {item.value for item in HttpMethod}
        template_method = (
            HttpMethod(parts.method) if parts.method in recognized else HttpMethod.GET
        )
        return RequestTemplate(
            method=template_method,
            raw_request=raw_text,
            raw_scheme=normalized_scheme,
            injection=InjectionPoint(
                location="raw_marker",
                name="raw",
                marker=marker,
            ),
        )

    normalized_method = method.strip().upper()
    if normalized_method not in {item.value for item in HttpMethod}:
        raise ValueError("--method 只能是 GET、POST、PUT、PATCH 或 DELETE")
    if not url or not url.strip():
        raise ValueError("--url 不能为空")
    url = url.strip()
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        raise ValueError("--url 必须是包含 http:// 或 https:// 的完整地址")
    base_url, params = split_url_query(url)
    injection_name = inject if inject is not None else (params[0].name if params else "id")
    injection_name = injection_name.strip()
    if not injection_name:
        raise ValueError("--inject 不能为空")
    if not any(param.name == injection_name for param in params):
        from models.request import KeyValue

        params.append(KeyValue(name=injection_name, value="1"))
    return RequestTemplate(
        method=HttpMethod(normalized_method),
        url=base_url,
        params=params,
        headers=parsed_headers,
        cookies=parsed_cookies,
        injection=InjectionPoint(
            location="url_param",
            name=injection_name,
        ),
    )


def _run_repl(
    template: RequestTemplate | None,
    *,
    authorized: bool,
    initial_trace: PayloadTrace | None = None,
) -> None:
    settings = _load_settings_or_exit()
    registry, report = _load_registry(settings)
    history = _new_history(settings)
    if report.errors:
        show_custom_report(report)
    session = ReplSession(
        settings,
        registry,
        history,
        template,
        authorization_confirmed=authorized,
        initial_trace=initial_trace,
    )
    session.run()


# --------------------------------------------------------------- root and repl
@app.callback(invoke_without_command=True)
def _root(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        _run_repl(None, authorized=False)


@app.command("repl")
def repl_command(
    url: Optional[str] = typer.Option(
        None,
        "--url",
        "-u",
        help="直接创建 URL 查询参数注入请求，例如 https://host/search?id=1",
    ),
    method: str = typer.Option(
        "GET", "--method", "-m", help="HTTP 方法: GET/POST/PUT/PATCH/DELETE"
    ),
    inject: Optional[str] = typer.Option(
        None, "--inject", "-i", help="URL 查询参数名；默认取 URL 中的第一个参数或 id"
    ),
    raw_file: Optional[Path] = typer.Option(
        None,
        "--raw-file",
        help="从文件读取完整 Raw HTTP 请求（文件内使用 {{INJECT}} 标记）",
    ),
    marker: str = typer.Option(
        "{{INJECT}}", "--marker", help="Raw 请求中的注入标记"
    ),
    scheme: str = typer.Option(
        "https",
        "--scheme",
        help="Raw 相对请求行的 scheme；明文 HTTP 目标请设为 http",
    ),
    header: Optional[list[str]] = typer.Option(
        None,
        "--header",
        "-H",
        help="附加请求头，例如 'Cookie: a=1'；可重复",
    ),
    cookie: Optional[list[str]] = typer.Option(
        None,
        "--cookie",
        help="附加 Cookie，例如 session=abc；可重复（仅结构化请求）",
    ),
    authorized: bool = typer.Option(
        False,
        "--authorized",
        help="声明已获得目标授权，跳过逐主机授权确认；每次发送仍会确认",
    ),
) -> None:
    """启动交互式 Repeater；不传 --url/--raw-file 时进入请求模板向导。"""

    try:
        template = _startup_template(
            url=url,
            method=method,
            inject=inject,
            raw_file=raw_file,
            marker=marker,
            scheme=scheme,
            headers=list(header or []),
            cookies=list(cookie or []),
        )
    except ValueError as exc:
        show_error(str(exc))
        raise typer.Exit(code=1) from exc
    _run_repl(template, authorized=authorized)


@app.command("replay")
def replay_command(
    history_id: int = typer.Argument(..., help="要加载的历史记录 ID"),
    authorized: bool = typer.Option(
        False,
        "--authorized",
        help="声明已获得目标授权，跳过逐主机授权确认；每次发送仍会确认",
    ),
) -> None:
    """加载一条历史记录并再次发送其请求（发送前仍需确认）。"""

    settings = _load_settings_or_exit()
    history = _new_history(settings)
    entry = history.get(history_id)
    if entry is None:
        show_error(f"找不到历史记录 #{history_id}")
        raise typer.Exit(code=1)
    try:
        template = entry.request_template()
        trace = PayloadTrace.from_dict(entry.trace)
    except Exception as exc:  # noqa: BLE001
        show_error(f"历史记录 #{history_id} 无法加载: {exc}")
        raise typer.Exit(code=1) from exc
    if entry.request_redacted:
        show_warning(
            "该历史请求中的敏感 Cookie/Authorization 等字段已脱敏；"
            "重新发送前需要恢复真实值，或开启 store_sensitive_history。"
        )
    console.print(
        f"已加载历史 #{history_id}；输入 :send 可再次预览并发送记录的最终 Payload。"
    )
    _run_repl(template, authorized=authorized, initial_trace=trace)


# ----------------------------------------------------------------- transforms
@transforms_app.command("list")
def transforms_list() -> None:
    """列出所有内置和自定义转换规则。"""

    settings = _load_settings_or_exit()
    registry, report = _load_registry(settings)
    show_custom_report(report)
    show_catalog(registry)


@transforms_app.command("new")
def transforms_new(
    name: str = typer.Argument(..., help="自定义规则文件名（不含 .py）"),
) -> None:
    """生成一个自定义转换规则 Python 文件。"""

    settings = _load_settings_or_exit()
    try:
        path = create_plugin_scaffold(settings.custom_rules_path(), name)
    except (ValueError, FileExistsError, OSError) as exc:
        show_error(str(exc))
        raise typer.Exit(code=1) from exc
    console.print(f"已创建自定义规则文件: {path}")
    console.print(
        "编辑 transform(payload, **kwargs) 后运行 "
        "`python main.py transforms list` 验证加载，"
        f"再在 REPL 中使用 :rule add custom_{name.lower()} 添加。"
    )


# -------------------------------------------------------------------- history
@history_app.command("list")
def history_list(
    limit: int = typer.Option(20, "--limit", "-n", help="最多显示的记录数"),
    offset: int = typer.Option(0, "--offset", help="跳过前面的记录数"),
) -> None:
    """列出历史记录（默认包含脱敏标记）。"""

    settings = _load_settings_or_exit()
    history = _new_history(settings)
    show_history(history.list(limit=limit, offset=offset))


@history_app.command("show")
def history_show(
    history_id: int = typer.Argument(..., help="历史记录 ID"),
) -> None:
    """显示一条历史记录的完整请求、响应与转换记录。"""

    settings = _load_settings_or_exit()
    history = _new_history(settings)
    entry = history.get(history_id)
    if entry is None:
        show_error(f"找不到历史记录 #{history_id}")
        raise typer.Exit(code=1)
    show_history_entry(entry)


@history_app.command("clear")
def history_clear(
    yes: bool = typer.Option(False, "--yes", "-y", help="不询问直接清空"),
) -> None:
    """清空本地 SQLite 历史记录。"""

    settings = _load_settings_or_exit()
    history = _new_history(settings)
    count = history.count()
    console.print(f"当前存在 {count} 条历史记录。")
    if count == 0:
        return
    if not yes and not typer.confirm("确认删除全部历史记录？", default=False):
        console.print("已取消。")
        return
    removed = history.clear()
    console.print(f"已删除 {removed} 条历史记录。")


# --------------------------------------------------------------------- config
@config_app.command("show")
def config_show() -> None:
    """显示当前运行设置。"""

    show_settings(_load_settings_or_exit())


@config_app.command("set")
def config_set(
    key: str = typer.Argument(..., help="设置项，例如 timeout / proxy / store_sensitive_history"),
    value: str = typer.Argument(..., help="新值；proxy 传 null 可清空"),
) -> None:
    """修改并保存一个标量设置项。"""

    settings = _load_settings_or_exit()
    try:
        normalized = apply_setting(settings, key, value)
        save_settings(settings)
    except (ValueError, OSError) as exc:
        show_error(str(exc))
        raise typer.Exit(code=1) from exc
    console.print(f"已设置 {key} = {normalized}")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
