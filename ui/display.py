"""Rich renderers for the interactive Repeater UI and CLI reports."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

from rich import box
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from config.settings import Settings, TransformConfig
from core.payload import PayloadTrace
from core.response import SearchHit, format_response_body
from models.request import RequestTemplate
from models.result import ResponseData
from transforms.base import RuleRegistry
from transforms.custom import CustomLoadReport

from .console import console


def _short(text: str, limit: int = 70) -> str:
    value = text.replace("\r", "\\r").replace("\n", "\\n")
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _clip(text: str, max_chars: int | None) -> tuple[str, bool]:
    if max_chars is None or len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


def show_banner(*, authorization_confirmed: bool = False) -> None:
    console.print(
        Panel(
            Text(
                "ManualSQLi — 手动 SQL 注入请求测试工具\n"
                "Burp Repeater 式流程：模板请求 → 手动 Payload → 可组合转换 → "
                "预览 → 明确确认后发送。\n"
                "不扫描、不枚举数据库。只测试你拥有明确授权的目标。",
                style="bold",
            ),
            border_style="cyan",
            title="ManualSQLi",
        )
    )
    if authorization_confirmed:
        console.print(
            Text(
                "本次会话已声明获得授权；每次发送仍要求确认。",
                style="yellow",
            )
        )


def show_error(message: str) -> None:
    console.print(Text(f"错误: {message}", style="bold red"))


def show_warning(message: str) -> None:
    console.print(Text(f"提示: {message}", style="yellow"))


def show_trace(trace: PayloadTrace) -> None:
    console.print(Panel(Text(trace.original, style="bold"), title="原始 Payload", border_style="cyan"))
    if not trace.steps:
        console.print(Text("没有启用任何转换规则；最终 Payload 与原始值相同。", style="dim"))
        console.print(
            Panel(
                Text(trace.final),
                title="最终 Payload",
                border_style="green",
            )
        )
    for index, step in enumerate(trace.steps, start=1):
        console.print(
            Text.assemble(
                (f"步骤 {index}/{len(trace.steps)}  ", "bold cyan"),
                (step.label, "bold"),
                (f"  [{step.rule}]", "dim"),
            )
        )
        params_text = json.dumps(step.params, ensure_ascii=False, default=str)
        console.print(Text(f"参数: {params_text}", style="dim"))
        console.print(Text(f"转换前: {step.before!r}", style="white"))
        console.print(Text(f"转换后: {step.after!r}", style="green"))
    if trace.steps:
        console.print(
            Panel(
                Text(trace.final),
                title="最终 Payload",
                border_style="green",
            )
        )


def show_preview(prepared: Any) -> None:
    if prepared.encoding_notes:
        console.print(Text("发送说明", style="bold"))
        for note in prepared.encoding_notes:
            console.print(Text(f"  • {note}", style="dim"))
    console.print(
        Panel(
            Text(prepared.preview),
            title="最终 HTTP 请求预览",
            border_style="yellow",
        )
    )


def _status_style(status_code: int) -> str:
    if 200 <= status_code < 300:
        return "bold green"
    if 300 <= status_code < 400:
        return "bold yellow"
    return "bold red"


def show_response(
    response: ResponseData,
    *,
    index: int | None = None,
    history_id: int | None = None,
    format_body: bool = True,
    max_chars: int | None = None,
) -> None:
    title = "响应"
    if index is not None:
        title += f" R{index}"
    if history_id is not None:
        title += f" / 历史 #{history_id}"
    console.print(
        Text.assemble(
            (f"{response.status_code}", _status_style(response.status_code)),
            (f" {response.reason_phrase}", "bold"),
            (f"  |  {response.elapsed_ms:.2f} ms  |  {response.length} 字节", "dim"),
        )
    )
    if response.content_type:
        console.print(Text(f"Content-Type: {response.content_type}", style="dim"))
    if response.url:
        console.print(Text(f"最终 URL: {response.url}", style="dim"))
    if response.truncated:
        console.print(
            Text(
                "响应体超过 max_response_bytes，只保存/显示了开头部分。",
                style="yellow",
            )
        )
    headers_text = (
        "\n".join(f"{name}: {value}" for name, value in response.headers)
        if response.headers
        else "(无响应头)"
    )
    console.print(Panel(Text(headers_text), title="响应头", border_style="blue"))
    body_text, lexer = (
        format_response_body(response) if format_body else (response.body, None)
    )
    body_text, clipped = _clip(body_text, max_chars)
    if not body_text:
        rendered = Text("(空响应体)", style="dim")
    elif lexer is not None:
        rendered = Syntax(body_text, lexer, word_wrap=True, line_numbers=False)
    else:
        rendered = Text(body_text)
    console.print(Panel(rendered, title="响应体", border_style="blue", expand=True))
    if clipped:
        console.print(
            Text(
                f"界面显示已截断到 max_display_chars={max_chars}；"
                "完整内容（在 max_response_bytes 范围内）保存在历史记录中。",
                style="dim",
            )
        )


def show_search_hits(hits: list[SearchHit], query: str) -> None:
    if not hits:
        console.print(Text(f"未找到关键字: {query!r}", style="yellow"))
        return
    console.print(
        Text(f"找到 {len(hits)} 处匹配（按行搜索，1 起始行号）", style="bold")
    )
    for hit in hits:
        console.print(
            Text(f"命中第 {hit.line_number} 行", style="bold cyan")
        )
        start = hit.line_number - len(hit.before)
        for offset, line in enumerate(hit.before):
            console.print(Text(f"{start + offset:>6} | {line}", style="dim"))
        console.print(
            Text(f"{hit.line_number:>6} | {hit.line}", style="bold yellow")
        )
        for offset, line in enumerate(hit.after, start=1):
            console.print(
                Text(
                    f"{hit.line_number + offset:>6} | {line}",
                    style="dim",
                )
            )


def show_diff(diff_text: str, left_label: str = "A", right_label: str = "B", *, max_chars: int | None = None) -> None:
    if not diff_text:
        console.print(Text(f"{left_label} 与 {right_label} 的响应体没有差异。", style="yellow"))
        return
    diff_text, clipped = _clip(diff_text, max_chars)
    console.print(
        Panel(
            Syntax(diff_text, "diff", word_wrap=True),
            title=f"响应差异 {left_label} → {right_label}",
            border_style="magenta",
        )
    )
    if clipped:
        console.print(Text("差异输出已截断。", style="dim"))


def show_rules(configs: list[TransformConfig], registry: RuleRegistry) -> None:
    if not configs:
        console.print(
            Text(
                "当前没有转换规则。使用 :rule add NAME 添加，"
                "输入 :catalog 查看可用规则。",
                style="dim",
            )
        )
        return
    table = Table(title="当前转换规则（按顺序执行）", box=box.SIMPLE_HEAVY)
    table.add_column("#", justify="right")
    table.add_column("启用")
    table.add_column("规则")
    table.add_column("名称")
    table.add_column("参数")
    for index, config in enumerate(configs, start=1):
        rule = registry.get(config.name)
        label = rule.label if rule else "未知规则"
        table.add_row(
            str(index),
            "是" if config.enabled else "否",
            Text(config.name, style="bold" if config.enabled else "dim"),
            Text(label, style="dim" if not config.enabled else ""),
            Text(
                json.dumps(config.params, ensure_ascii=False, default=str),
                style="dim" if not config.enabled else "",
            ),
        )
    console.print(table)


def _param_summary(rule: Any) -> str:
    parts: list[str] = []
    if rule.defaults:
        parts.append(
            "默认: " + json.dumps(rule.defaults, ensure_ascii=False, default=str)
        )
    if rule.required_params:
        parts.append("必填: " + ", ".join(rule.required_params))
    return "；".join(parts) if parts else "-"


def show_catalog(registry: RuleRegistry) -> None:
    table = Table(title="可用转换规则", box=box.SIMPLE_HEAVY, show_lines=True)
    table.add_column("规则名")
    table.add_column("名称")
    table.add_column("说明")
    table.add_column("参数")
    for name in registry.names():
        rule = registry.require(name)
        table.add_row(
            Text(name, style="bold cyan"),
            Text(rule.label),
            Text(rule.description),
            Text(_param_summary(rule), style="dim"),
        )
    console.print(table)
    console.print(
        Text(
            "添加示例: :rule add case mode=lower    "
            "配置参数示例: :rule params 2 mode=lower",
            style="dim",
        )
    )


def show_custom_report(report: CustomLoadReport) -> None:
    if report.loaded:
        console.print(
            Text(
                f"已加载自定义规则: {', '.join(report.loaded)}",
                style="green",
            )
        )
    if report.errors:
        console.print(Text("自定义规则加载错误:", style="bold red"))
        for error in report.errors:
            console.print(Text(f"  • {error}", style="red"))


def show_history(entries: list[Any]) -> None:
    if not entries:
        console.print(Text("还没有历史记录。", style="dim"))
        return
    table = Table(title="历史记录（新 → 旧）", box=box.SIMPLE_HEAVY)
    table.add_column("ID", justify="right")
    table.add_column("时间")
    table.add_column("方法")
    table.add_column("URL")
    table.add_column("状态", justify="right")
    table.add_column("耗时 ms", justify="right")
    table.add_column("原始 Payload")
    table.add_column("最终 Payload")
    table.add_column("脱敏")
    for entry in entries:
        table.add_row(
            str(entry.id),
            Text(entry.created_at, style="dim"),
            Text(entry.method),
            Text(entry.url, overflow="fold"),
            str(entry.status_code),
            f"{entry.elapsed_ms:.1f}",
            Text(_short(entry.original_payload, 40)),
            Text(_short(entry.final_payload, 40)),
            "是" if entry.redacted else "",
        )
    console.print(table)


def show_history_entry(entry: Any) -> None:
    title = f"历史 #{entry.id}"
    console.print(Text(f"{title}  |  {entry.created_at}", style="bold"))
    if entry.request_redacted:
        console.print(
            Text(
                "该历史请求中的敏感 Cookie/Authorization 等字段已脱敏；"
                "重新发送前需要恢复真实值，或在设置中开启 "
                "store_sensitive_history。",
                style="yellow",
            )
        )
    elif entry.response_redacted:
        console.print(
            Text(
                "该历史响应中的 Set-Cookie 等敏感响应头已脱敏。",
                style="yellow",
            )
        )
    if entry.trace:
        try:
            show_trace(PayloadTrace.from_dict(entry.trace))
        except Exception as exc:  # noqa: BLE001
            console.print(Text(f"无法显示 Payload 转换步骤: {exc}", style="red"))
    if entry.wire:
        preview = _format_wire_preview(entry.wire)
        console.print(Panel(Text(preview), title="HTTP 请求", border_style="yellow"))
        notes = entry.wire.get("encoding_notes") or []
        for note in notes:
            console.print(Text(f"  • {note}", style="dim"))
    if entry.request:
        try:
            show_template(entry.request_template())
        except Exception as exc:  # noqa: BLE001
            console.print(Text(f"无法显示请求模板: {exc}", style="red"))
    try:
        response = entry.response_data()
    except Exception as exc:  # noqa: BLE001
        console.print(Text(f"无法显示历史响应: {exc}", style="red"))
        return
    show_response(response, history_id=entry.id)


def _format_wire_preview(wire: dict[str, Any]) -> str:
    url = str(wire.get("url", ""))
    split = urlsplit(url)
    target = split.path or "/"
    if split.query:
        target += "?" + split.query
    lines = [f"{wire.get('method', 'GET')} {target} HTTP/1.1"]
    for item in wire.get("headers") or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            lines.append(f"{item[0]}: {item[1]}")
    preview = "\n".join(lines)
    if wire.get("has_body"):
        preview += "\n\n" + str(wire.get("body", ""))
    return preview


def show_template(template: RequestTemplate) -> None:
    if template.is_raw:
        console.print(
            Panel(
                Text(template.raw_request or ""),
                title=f"Raw HTTP 请求模板（注入位置使用标记 {template.injection.marker}）",
                border_style="cyan",
            )
        )
        return
    lines = [
        f"Method: {template.method.value}",
        f"URL: {template.url}",
    ]
    if template.params:
        lines.append("URL 查询参数:")
        lines.extend(f"  {item.name}={item.value}" for item in template.params)
    else:
        lines.append("URL 查询参数: (无)")
    lines.append(
        f"注入位置: {template.injection.location.value}  "
        f"参数/路径: {template.injection.name}"
    )
    if template.headers:
        lines.append("请求头:")
        lines.extend(f"  {name}: {value}" for name, value in template.headers.items())
    else:
        lines.append("请求头: (无)")
    if template.cookies:
        lines.append("Cookies:")
        lines.extend(f"  {name}={value}" for name, value in template.cookies.items())
    lines.append(f"请求体类型: {template.body_type.value}")
    if template.body_type.value == "form":
        lines.append("表单字段:")
        lines.extend(f"  {item.name}={item.value}" for item in template.form_fields)
    elif template.body_type.value == "json":
        lines.append(
            "JSON 正文: "
            + json.dumps(template.json_body, ensure_ascii=False, indent=2)
        )
    elif template.body_type.value == "multipart":
        lines.append("Multipart 字段:")
        lines.extend(
            f"  {item.name}={item.value}" for item in template.multipart_fields
        )
    console.print(
        Panel(Text("\n".join(lines)), title="当前请求模板", border_style="cyan")
    )


def show_settings(settings: Settings) -> None:
    table = Table(title="运行设置", box=box.SIMPLE_HEAVY)
    table.add_column("设置项")
    table.add_column("值")
    for key in (
        "timeout",
        "verify_tls",
        "follow_redirects",
        "proxy",
        "max_response_bytes",
        "max_display_chars",
        "store_sensitive_history",
        "history_db",
        "custom_rules_dir",
    ):
        table.add_row(Text(key), Text(str(getattr(settings, key))))
    console.print(table)
    console.print(
        Text(
            "历史记录文件: " + str(settings.history_path()),
            style="dim",
        )
    )
    console.print(
        Text(
            "自定义规则目录: " + str(settings.custom_rules_path()),
            style="dim",
        )
    )


def show_responses(responses: list[tuple[int | None, ResponseData]]) -> None:
    if not responses:
        console.print(Text("本次会话还没有响应。", style="dim"))
        return
    table = Table(title="本次会话响应", box=box.SIMPLE_HEAVY)
    table.add_column("引用")
    table.add_column("历史")
    table.add_column("状态")
    table.add_column("耗时 ms", justify="right")
    table.add_column("长度")
    table.add_column("Content-Type")
    table.add_column("URL")
    for index, (history_id, response) in enumerate(responses, start=1):
        table.add_row(
            Text(f"R{index}", style="bold cyan"),
            f"#{history_id}" if history_id is not None else "-",
            str(response.status_code),
            f"{response.elapsed_ms:.1f}",
            str(response.length),
            Text(response.content_type or "-"),
            Text(response.url, overflow="fold"),
        )
    console.print(table)


def show_help() -> None:
    commands = [
        ("直接输入 Payload", "执行已启用规则、显示每个转换步骤和请求预览，并询问是否发送"),
        (":help", "显示本帮助"),
        (":new", "进入请求模板向导（URL / 表单 / JSON / Multipart / Raw HTTP）"),
        (":template", "显示当前请求模板"),
        (":inject NAME", "切换注入参数（URL/表单/JSON 路径/Multipart 字段；Raw 时为标记）"),
        (":rules", "显示规则顺序、启用状态和参数"),
        (":catalog", "显示所有可用的内置与自定义规则"),
        (":rule add NAME [key=value ...]", "把规则追加到末尾"),
        (":rule on INDEX / :rule off INDEX", "启用或禁用规则（INDEX 从 1 开始）"),
        (":rule remove INDEX", "删除规则"),
        (":rule move INDEX NEW_INDEX", "调整规则顺序"),
        (":rule params INDEX key=value ...", "修改参数（可一次改多个）"),
        (":rule scaffold NAME", "生成自定义 Python 规则文件后手动编辑"),
        (":rule refresh", "重新加载自定义规则"),
        (":rule clear", "清空当前规则列表"),
        (":send", "再次预览并发送最近一次成功转换的最终 Payload"),
        (":responses", "列出自本次会话启动以来保存的响应"),
        (":show R#", "查看本次会话中保存的响应，例如 :show R2"),
        (":search [R#] 关键字", "在当前/指定响应正文中按行搜索"),
        (":diff R# R#", "比较两个已保存的响应正文"),
        (":history [数量]", "列出 SQLite 历史记录"),
        (":load ID", "加载历史请求模板和原始 Payload 转换记录（不发送）"),
        (":settings", "显示运行设置"),
        (":quit", "退出"),
    ]
    table = Table(box=box.SIMPLE_HEAVY, show_lines=True)
    table.add_column("命令", style="bold cyan", no_wrap=True)
    table.add_column("作用")
    for command, description in commands:
        table.add_row(Text(command), Text(description))
    console.print(table)
    console.print(
        Text(
            "提示: 发送前询问默认是 No；每次新主机的首次发送还必须确认已获得测试授权。\n"
            "提示: payload ❯ 支持 ↑/↓ 历史、←/→ 光标、Home/End 行首尾；"
            "Ctrl+C 取消当前输入，空输入 Ctrl+D 或 :quit 退出。",
            style="dim",
        )
    )
