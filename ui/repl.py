"""Interactive Repeater-like REPL session."""

from __future__ import annotations

import copy
import re
import shlex
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from rich.markup import escape
from rich.prompt import Confirm
from rich.text import Text

from config.settings import Settings, TransformConfig, get_data_dir, save_settings
from core.history import HistoryEntry, HistoryStore
from core.payload import PayloadTrace
from core.request import (
    HttpSender,
    RequestBuildError,
    RequestBuilder,
    RequestSendError,
    get_json_at_path,
    parse_json_path,
    set_json_at_path,
)
from core.response import search_body, unified_body_diff
from core.transform import run_pipeline
from models.request import RequestTemplate
from models.result import ResponseData
from transforms import TransformError, RuleRegistry
from transforms.base import TransformRule
from transforms.custom import create_plugin_scaffold

from .console import console
from .display import (
    show_banner,
    show_catalog,
    show_custom_report,
    show_diff,
    show_error,
    show_help,
    show_history,
    show_history_entry,
    show_preview,
    show_responses,
    show_response,
    show_rules,
    show_search_hits,
    show_settings,
    show_template,
    show_trace,
    show_warning,
)
from .editor import RequestWizard
from .line_history import PayloadPromptHistory

_PARAM_TOKEN_RE = re.compile(r"^[^=\s]+=.*$", re.S)
_RESPONSE_REF_RE = re.compile(r"^[Rr](\d+)$")


class ReplSession:
    def __init__(
        self,
        settings: Settings,
        registry: RuleRegistry,
        history: HistoryStore,
        template: RequestTemplate | None = None,
        *,
        authorization_confirmed: bool = False,
        initial_trace: PayloadTrace | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.history = history
        self.template = template
        self.authorization_confirmed = authorization_confirmed
        self.sender = HttpSender(settings)
        self.builder = RequestBuilder()
        self.last_trace: PayloadTrace | None = initial_trace
        self.responses: list[tuple[int | None, ResponseData]] = []
        self.approved_hosts: set[str] = set()
        self.quit_requested = False
        self._initial_trace_shown = False
        self.prompt_history = PayloadPromptHistory(get_data_dir() / "repl_history")

    # ------------------------------------------------------------------ loop
    def run(self) -> None:
        show_banner(authorization_confirmed=self.authorization_confirmed)
        if self.template is None:
            console.print(Text("尚未配置请求模板。先完成请求向导。", style="bold"))
            self._cmd_new()
            if self.template is not None:
                # _cmd_new already rendered the new template.
                show_rules(self.settings.rules, self.registry)
        else:
            show_template(self.template)
            show_rules(self.settings.rules, self.registry)
        if self.last_trace is not None:
            show_trace(self.last_trace)
            console.print(
                Text(
                    "已加载记录中的最终 Payload；输入 :send 可再次预览并发送。",
                    style="dim",
                )
            )

        self.prompt_history.enable()
        try:
            while not self.quit_requested:
                try:
                    line = console.input("\n[bold cyan]payload ❯ [/bold cyan]")
                except (EOFError, KeyboardInterrupt):
                    console.print()
                    break
                if not line.strip():
                    continue
                self.prompt_history.add(line)
                stripped = line.lstrip()
                try:
                    if stripped.startswith(":"):
                        command = stripped[1:].strip()
                        if not command:
                            show_help()
                        else:
                            self._handle_command(command)
                    else:
                        self._handle_payload(line)
                except (EOFError, KeyboardInterrupt):
                    console.print()
                    show_warning("操作已取消")
                except Exception as exc:  # noqa: BLE001 - keep the REPL alive
                    show_error(str(exc))
        finally:
            self.prompt_history.close()

        console.print(Text("已退出 ManualSQLi。", style="dim"))

    # ------------------------------------------------------------- commands
    def _handle_command(self, command: str) -> None:
        name, _, raw_args = command.partition(" ")
        name = name.lower()
        args = raw_args.strip()

        if name in {"q", "quit", "exit"}:
            self.quit_requested = True
        elif name in {"h", "help", "?"}:
            show_help()
        elif name == "new":
            self._cmd_new()
        elif name == "template":
            self._show_template()
        elif name == "inject":
            self._cmd_inject(args)
        elif name == "rules":
            show_rules(self.settings.rules, self.registry)
        elif name == "catalog":
            self._reload_custom(show=True)
            show_catalog(self.registry)
        elif name == "rule":
            self._cmd_rule(args)
        elif name == "send":
            self._cmd_send()
        elif name == "responses":
            show_responses(self.responses)
        elif name == "show":
            self._cmd_show_response(args)
        elif name == "search":
            self._cmd_search(args)
        elif name == "diff":
            self._cmd_diff(args)
        elif name == "history":
            self._cmd_history(args)
        elif name == "load":
            self._cmd_load(args)
        elif name == "settings":
            show_settings(self.settings)
        else:
            show_error(f"未知命令 {name!r}；输入 :help 查看帮助")

    def _cmd_new(self) -> None:
        try:
            template = RequestWizard().run()
        except (EOFError, KeyboardInterrupt):
            console.print()
            show_warning("已取消新建请求")
            return
        self.template = template
        self.last_trace = None
        console.print(Text("请求模板已创建。", style="green"))
        show_template(template)
        console.print(
            Text(
                "直接输入 SQL Payload 即可转换、预览；发送前会再次确认。",
                style="dim",
            )
        )

    def _cmd_inject(self, args: str) -> None:
        if self.template is None:
            show_warning("尚未配置请求模板，使用 :new 创建。")
            return
        tokens = self._split_args(args)
        if len(tokens) != 1:
            show_error("用法: :inject NAME（Raw 模式下 NAME 是注入标记）")
            return
        name = tokens[0]
        injection = self.template.injection
        location = injection.location

        if self.template.is_raw:
            raw = self.template.raw_request or ""
            if not name:
                show_error("Raw 注入标记不能为空")
                return
            if name not in raw:
                show_error(f"Raw 请求中未找到注入标记 {name!r}")
                return
            injection.marker = name
            console.print(Text(f"已切换 Raw 注入标记: {name}", style="green"))
            show_template(self.template)
            return

        if location.value == "url_param":
            available = {param.name for param in self.template.params}
            available.update(
                param_name
                for param_name, _ in parse_qsl(
                    urlsplit(self.template.url).query, keep_blank_values=True
                )
            )
            if name not in available:
                show_error(
                    f"URL 参数 {name!r} 不存在；可用: "
                    + (", ".join(sorted(available)) or "(无)")
                )
                return
            injection.name = name
        elif location.value == "form":
            available = {item.name for item in self.template.form_fields}
            if name not in available:
                show_error(
                    f"表单字段 {name!r} 不存在；可用: "
                    + (", ".join(sorted(available)) or "(无)")
                )
                return
            injection.name = name
        elif location.value == "json":
            try:
                path_tokens = parse_json_path(name)
            except RequestBuildError as exc:
                show_error(str(exc))
                return
            try:
                get_json_at_path(self.template.json_body, path_tokens)
            except RequestBuildError:
                # Allow a new leaf when an existing object can hold it, matching
                # RequestBuilder's behavior.
                try:
                    candidate = copy.deepcopy(self.template.json_body)
                    set_json_at_path(candidate, path_tokens, "1")
                except RequestBuildError as exc:
                    show_error(str(exc))
                    return
                set_json_at_path(self.template.json_body, path_tokens, "1")
            injection.name = name
        elif location.value == "multipart":
            available = {item.name for item in self.template.multipart_fields}
            if name not in available:
                show_error(
                    f"multipart 字段 {name!r} 不存在；可用: "
                    + (", ".join(sorted(available)) or "(无)")
                )
                return
            injection.name = name
        else:
            show_error("当前注入位置不支持 :inject")
            return

        console.print(Text(f"已切换注入参数: {name}", style="green"))
        show_template(self.template)

    def _show_template(self) -> None:
        if self.template is None:
            show_warning("尚未配置请求模板，使用 :new 创建。")
            return
        show_template(self.template)

    def _cmd_send(self) -> None:
        if self.last_trace is None:
            show_warning("还没有可发送的 Payload。直接输入一个 Payload，或使用 :load ID。")
            return
        self._preview_and_send(self.last_trace)

    def _reload_custom(self, *, show: bool) -> None:
        report = self.registry.load_custom(self.settings.custom_rules_path())
        if show or report.errors:
            show_custom_report(report)

    def _cmd_rule(self, args: str) -> None:
        subcommand, _, rest = args.partition(" ")
        subcommand = subcommand.lower()
        rest = rest.strip()
        if not subcommand:
            show_rules(self.settings.rules, self.registry)
            return
        if subcommand == "add":
            self._rule_add(rest)
        elif subcommand == "on":
            self._rule_toggle(rest, True)
        elif subcommand == "off":
            self._rule_toggle(rest, False)
        elif subcommand == "remove":
            self._rule_remove(rest)
        elif subcommand == "move":
            self._rule_move(rest)
        elif subcommand == "params":
            self._rule_params(rest)
        elif subcommand == "scaffold":
            self._rule_scaffold(rest)
        elif subcommand == "refresh":
            self._reload_custom(show=True)
            show_rules(self.settings.rules, self.registry)
        elif subcommand == "clear":
            self.settings.rules = []
            save_settings(self.settings)
            show_rules(self.settings.rules, self.registry)
        else:
            show_error(
                "未知 :rule 子命令。可用: add, on, off, remove, move, params, "
                "scaffold, refresh, clear"
            )

    def _rule_add(self, args: str) -> None:
        tokens = self._split_args(args)
        if not tokens:
            show_error("用法: :rule add NAME [key=value ...]")
            return
        name = tokens[0]
        supplied = self._parse_param_tokens(tokens[1:])
        rule = self.registry.get(name)
        if rule is None:
            self._reload_custom(show=False)
            rule = self.registry.get(name)
        if rule is None:
            try:
                self.registry.require(name)
            except TransformError as exc:
                show_error(str(exc))
            return
        coerced = self._coerce_with_reference(rule, supplied, {})
        try:
            effective = rule.resolve_params(coerced)
        except TransformError as exc:
            show_error(str(exc))
            return
        config = TransformConfig(
            name=rule.name,
            enabled=True,
            params=effective,
        )
        self.settings.rules.append(config)
        save_settings(self.settings)
        console.print(
            Text(
                f"已添加规则 {rule.name}（{rule.label}）。", style="green"
            )
        )
        show_rules(self.settings.rules, self.registry)

    def _rule_toggle(self, args: str, enabled: bool) -> None:
        index, config = self._get_rule(args)
        if config is None:
            return
        config.enabled = enabled
        save_settings(self.settings)
        state = "启用" if enabled else "禁用"
        console.print(Text(f"已{state}规则 #{index}: {config.name}", style="green"))
        show_rules(self.settings.rules, self.registry)

    def _rule_remove(self, args: str) -> None:
        index, config = self._get_rule(args)
        if config is None:
            return
        removed = self.settings.rules.pop(index - 1)
        save_settings(self.settings)
        console.print(Text(f"已删除规则 #{index}: {removed.name}", style="green"))
        show_rules(self.settings.rules, self.registry)

    def _rule_move(self, args: str) -> None:
        tokens = self._split_args(args)
        if len(tokens) != 2:
            show_error("用法: :rule move INDEX NEW_INDEX")
            return
        try:
            old_index = int(tokens[0])
            new_index = int(tokens[1])
        except ValueError:
            show_error("INDEX 和 NEW_INDEX 必须是整数")
            return
        total = len(self.settings.rules)
        if not 1 <= old_index <= total or not 1 <= new_index <= total:
            show_error(f"规则序号必须在 1 到 {total} 之间")
            return
        config = self.settings.rules.pop(old_index - 1)
        self.settings.rules.insert(new_index - 1, config)
        save_settings(self.settings)
        console.print(
            Text(
                f"已将 {config.name} 从 #{old_index} 移动到 #{new_index}。",
                style="green",
            )
        )
        show_rules(self.settings.rules, self.registry)

    def _rule_params(self, args: str) -> None:
        tokens = self._split_args(args)
        if len(tokens) < 2:
            show_error("用法: :rule params INDEX key=value [key=value ...]")
            return
        index_token = tokens[0]
        supplied = self._parse_param_tokens(tokens[1:])
        try:
            index = int(index_token)
        except ValueError:
            show_error("INDEX 必须是整数")
            return
        if not 1 <= index <= len(self.settings.rules):
            show_error(f"规则序号必须在 1 到 {len(self.settings.rules)} 之间")
            return
        config = self.settings.rules[index - 1]
        rule = self.registry.get(config.name)
        if rule is None:
            show_error(f"未知规则 {config.name!r}；无法解析参数")
            return
        coerced = self._coerce_with_reference(rule, supplied, config.params)
        merged = {**config.params, **coerced}
        try:
            effective = rule.resolve_params(merged)
        except TransformError as exc:
            show_error(str(exc))
            return
        # Replace the Pydantic model to keep validation/assignment predictable.
        self.settings.rules[index - 1] = TransformConfig(
            name=config.name,
            enabled=config.enabled,
            params=effective,
        )
        save_settings(self.settings)
        console.print(
            Text(
                f"已更新规则 #{index}: {config.name}",
                style="green",
            )
        )
        show_rules(self.settings.rules, self.registry)

    def _rule_scaffold(self, args: str) -> None:
        tokens = self._split_args(args)
        if len(tokens) != 1:
            show_error("用法: :rule scaffold NAME")
            return
        try:
            path = create_plugin_scaffold(
                self.settings.custom_rules_path(), tokens[0]
            )
        except (ValueError, FileExistsError, OSError) as exc:
            show_error(str(exc))
            return
        console.print(Text(f"已创建自定义规则文件: {path}", style="green"))
        console.print(
            Text(
                "编辑该文件定义 transform(payload, **kwargs) 后，"
                f"执行 :rule refresh，再用 :rule add custom_{tokens[0].lower()} 添加。",
                style="dim",
            )
        )

    def _get_rule(self, args: str) -> tuple[int, TransformConfig | None]:
        tokens = self._split_args(args)
        if len(tokens) != 1:
            show_error("需要一个规则序号 INDEX")
            return 0, None
        try:
            index = int(tokens[0])
        except ValueError:
            show_error("INDEX 必须是整数")
            return 0, None
        if not 1 <= index <= len(self.settings.rules):
            show_error(f"规则序号必须在 1 到 {len(self.settings.rules)} 之间")
            return 0, None
        return index, self.settings.rules[index - 1]

    @staticmethod
    def _split_args(args: str) -> list[str]:
        try:
            return shlex.split(args, posix=True)
        except ValueError as exc:
            raise ValueError(f"无法解析参数: {exc}") from exc

    @staticmethod
    def _parse_param_tokens(tokens: list[str]) -> dict[str, str]:
        provided: dict[str, str] = {}
        for token in tokens:
            if not _PARAM_TOKEN_RE.match(token):
                raise ValueError(f"参数格式应为 key=value: {token!r}")
            key, value = token.split("=", 1)
            provided[key] = value
        return provided

    def _coerce_with_reference(
        self,
        rule: TransformRule,
        supplied: dict[str, str],
        current: dict[str, Any],
    ) -> dict[str, Any]:
        coerced: dict[str, Any] = {}
        for key, raw in supplied.items():
            reference = current.get(key, rule.defaults.get(key))
            coerced[key] = _coerce_value(raw, reference)
        return coerced

    def _cmd_show_response(self, args: str) -> None:
        tokens = self._split_args(args)
        if len(tokens) != 1:
            show_error("用法: :show R#")
            return
        index = _parse_response_ref(tokens[0])
        if index is None:
            show_error("响应引用应类似 R1、R2")
            return
        item = self._get_response(index)
        if item is None:
            return
        history_id, response = item
        show_response(
            response,
            index=index,
            history_id=history_id,
            max_chars=self.settings.display_limit(),
        )

    def _cmd_search(self, args: str) -> None:
        if not args:
            show_error("用法: :search [R#] 关键字")
            return
        match = re.match(r"^[Rr](\d+)\s+(.+)$", args, flags=re.S)
        if match:
            index = int(match.group(1))
            query = match.group(2)
        else:
            index = len(self.responses)
            query = args
        if not query:
            show_error("搜索关键字不能为空")
            return
        if not self.responses:
            show_warning("本次会话还没有响应可搜索。")
            return
        item = self._get_response(index)
        if item is None:
            return
        _, response = item
        hits = search_body(response.body, query, case_sensitive=False, context=1)
        console.print(
            Text(
                f"在 R{index} 中搜索（不区分大小写）",
                style="bold",
            )
        )
        show_search_hits(hits, query)

    def _cmd_diff(self, args: str) -> None:
        tokens = self._split_args(args)
        if len(tokens) != 2:
            show_error("用法: :diff R# R#")
            return
        indexes = [_parse_response_ref(token) for token in tokens]
        if any(index is None for index in indexes):
            show_error("响应引用应类似 R1、R2")
            return
        left_index, right_index = indexes[0], indexes[1]
        assert left_index is not None and right_index is not None
        left_item = self._get_response(left_index)
        right_item = self._get_response(right_index)
        if left_item is None or right_item is None:
            return
        diff = unified_body_diff(
            left_item[1].body,
            right_item[1].body,
            left_label=f"R{left_index}",
            right_label=f"R{right_index}",
        )
        show_diff(
            diff,
            left_label=f"R{left_index}",
            right_label=f"R{right_index}",
            max_chars=self.settings.display_limit(),
        )

    def _cmd_history(self, args: str) -> None:
        tokens = self._split_args(args)
        if len(tokens) > 1:
            show_error("用法: :history [数量]")
            return
        limit = 20
        if tokens:
            try:
                limit = int(tokens[0])
            except ValueError:
                show_error("数量必须是整数")
                return
            if limit < 1:
                show_error("数量必须大于 0")
                return
        show_history(self.history.list(limit=limit))

    def _cmd_load(self, args: str) -> None:
        tokens = self._split_args(args)
        if len(tokens) != 1:
            show_error("用法: :load ID")
            return
        try:
            history_id = int(tokens[0])
        except ValueError:
            show_error("历史 ID 必须是整数")
            return
        entry = self.history.get(history_id)
        if entry is None:
            show_error(f"找不到历史记录 #{history_id}")
            return
        self._load_entry(entry, show_record=False)

    def _load_entry(self, entry: HistoryEntry, *, show_record: bool = True) -> None:
        try:
            template = entry.request_template()
        except Exception as exc:  # noqa: BLE001
            show_error(f"历史请求模板无法加载: {exc}")
            return
        self.template = template
        self.last_trace = PayloadTrace.from_dict(entry.trace)
        if entry.request_redacted:
            show_warning(
                "该历史请求中的 Cookie/Authorization 等敏感字段已脱敏；"
                "重新发送前需恢复真实值，或在设置中开启 store_sensitive_history。"
            )
        console.print(
            Text(
                f"已加载历史 #{entry.id}。输入 :send 可再次预览并发送已记录的最终 Payload。",
                style="green",
            )
        )
        if show_record:
            show_history_entry(entry)
        else:
            show_template(template)
            if self.last_trace is not None:
                show_trace(self.last_trace)
        console.print(
            Text(
                "直接输入新的 Payload 会使用当前启用的规则重新转换；"
                "历史中的转换记录不会自动加入当前规则列表。",
                style="dim",
            )
        )

    def _get_response(self, index: int) -> tuple[int | None, ResponseData] | None:
        if not 1 <= index <= len(self.responses):
            show_error(f"响应 R{index} 不存在；当前共有 {len(self.responses)} 个响应。")
            return None
        return self.responses[index - 1]

    # --------------------------------------------------------------- payload
    def _handle_payload(self, payload: str) -> None:
        if self.template is None:
            show_error("尚未配置请求模板；先使用 :new 创建请求。")
            return
        try:
            trace = run_pipeline(payload, self.settings.rules, self.registry)
        except TransformError as exc:
            show_error(str(exc))
            return
        self.last_trace = trace
        show_trace(trace)
        self._preview_and_send(trace)

    def _preview_and_send(self, trace: PayloadTrace) -> None:
        try:
            prepared = self.builder.build(self.template, trace.final) if self.template else None
        except RequestBuildError as exc:
            show_error(str(exc))
            return
        if prepared is None:
            show_error("尚未配置请求模板。")
            return
        show_preview(prepared)
        if not self._confirm("发送该请求？（默认不发）"):
            console.print(
                Text(
                    "未发送。输入 :send 可再次预览并确认发送最近的最终 Payload。",
                    style="dim",
                )
            )
            return
        if not self._confirm_authorization(prepared.url):
            return
        try:
            response = self.sender.send(prepared)
        except RequestSendError as exc:
            show_error(str(exc))
            return

        history_id: int | None = None
        try:
            history_id = self.history.save(
                trace=trace,
                template=self.template,
                prepared=prepared,
                response=response,
            )
        except Exception as exc:  # noqa: BLE001 - do not hide the network response
            show_error(f"响应已收到，但写入历史失败: {exc}")

        self.responses.append((history_id, response))
        index = len(self.responses)
        show_response(
            response,
            index=index,
            history_id=history_id,
            max_chars=self.settings.display_limit(),
        )
        if history_id is not None:
            console.print(
                Text(
                    f"已保存历史 #{history_id}。输入 :search 关键字 或 :diff R1 R2 可分析响应。",
                    style="dim",
                )
            )

    def _confirm(self, prompt_text: str) -> bool:
        try:
            return bool(Confirm.ask(prompt_text, default=False))
        except (EOFError, KeyboardInterrupt):
            console.print()
            return False

    def _confirm_authorization(self, url: str) -> bool:
        if self.authorization_confirmed:
            return True
        host = (urlsplit(url).hostname or "").lower()
        if not host:
            show_error("无法识别目标主机，拒绝发送。")
            return False
        if host in self.approved_hosts:
            return True
        console.print(
            Text(
                "授权确认: 该工具只允许测试你拥有明确授权的系统。"
                "请确保目标、方法和测试时间均在授权范围内。",
                style="yellow",
            )
        )
        prompt = (
            f"我确认已获得对 {escape(host)} 的手动测试授权"
        )
        if not self._confirm(prompt):
            show_warning("未确认授权，请求未发送。")
            return False
        self.approved_hosts.add(host)
        return True


def _coerce_value(raw: str, reference: Any) -> Any:
    if isinstance(reference, bool):
        normalized = raw.strip().lower()
        if normalized in {"1", "true", "yes", "y", "on"}:
            return True
        if normalized in {"0", "false", "no", "n", "off"}:
            return False
        raise ValueError(f"无法将 {raw!r} 解析为布尔值（true/false）")
    if isinstance(reference, int) and not isinstance(reference, bool):
        try:
            return int(raw)
        except ValueError as exc:
            raise ValueError(f"参数 {raw!r} 需要整数") from exc
    if isinstance(reference, float):
        try:
            return float(raw)
        except ValueError as exc:
            raise ValueError(f"参数 {raw!r} 需要数字") from exc
    return raw


def _parse_response_ref(token: str) -> int | None:
    match = _RESPONSE_REF_RE.match(token)
    if not match:
        return None
    return int(match.group(1))
