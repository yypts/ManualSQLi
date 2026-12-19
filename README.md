# ManualSQLi

ManualSQLi 是一个轻量级、交互式的手动 SQL 注入请求测试工具。它参考 Burp Repeater 的工作方式，而不是 SQLMap 的自动扫描方式：你保留请求模板，手动选择 Payload、转换规则和注入位置，每一步都能看到转换结果与最终 HTTP 请求，确认后才会发送。

它不包含字典、批量扫描、自动化数据库枚举或时间盲注探测。所有请求都由用户显式输入并逐次确认。

> **仅用于你有明确授权的目标。** 默认情况下，每次发送都会询问确认（默认 No），每个主机在本次会话首次发送前还要确认已获得手动测试授权。使用 `--authorized` 表示你已经声明获得授权，它只会跳过逐主机授权询问，不会跳过发送确认。

## 功能

- URL 查询参数、`application/x-www-form-urlencoded`、`application/json`、`multipart/form-data` 与 Raw HTTP 请求。
- 手动选择注入参数或 JSON 路径；保留同一请求中的其他参数。
- 可组合的 Payload 转换规则，按用户指定顺序执行，支持启用、禁用、排序和参数配置。
- 每一步转换都展示转换前、转换后内容，原始 Payload 独立保留。
- 最终 HTTP 请求预览和默认不发送的确认。
- httpx 发送，支持超时、HTTP 代理、TLS 校验开关、重定向控制、自定义请求头与 Cookie。
- 响应状态码、耗时、响应头、正文、长度、Content-Type 展示；JSON/HTML 格式化。
- 响应正文按行搜索、两个响应正文的 unified diff、本次会话的多个响应保存。
- SQLite 历史记录，包含原始/最终 Payload、转换步骤、请求、响应、状态码、耗时和时间戳。
- Cookie、Set-Cookie、Authorization 等敏感请求/响应头默认脱敏。
- 自定义 Python 转换插件，支持文件发现、参数默认值与重新加载。
- `payload ❯` 提示符由 `prompt_toolkit` 提供行编辑：方向键移动光标/切换历史，长行与中文正确换行，跨会话输入历史。

## 安装

要求 Python 3.12 或更高版本。

```bash
cd ManualSQLi
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py --help
```

也可以不激活虚拟环境，直接运行 `.venv/bin/python main.py ...`。

数据默认保存在 `~/.manualsqi/`。历史数据库在首次启动时初始化、发送后写入记录；设置文件在修改设置或规则时创建；自定义规则目录在首次创建规则时创建：

```text
~/.manualsqi/
├── settings.json
├── history.db
├── repl_history         # payload/命令输入历史（prompt_toolkit FileHistory）
└── transforms/          # 自定义转换规则
```

可用 `MANUALSQLI_HOME` 改变数据目录；`MANUALSQLI_CONFIG` 可直接指定设置 JSON 文件路径。

## 快速开始

### 1. 进入请求模板向导

```bash
python main.py
```

等价于 `python main.py repl`（不带 `--url`/`--raw-file`）。向导支持五种注入位置：

1. URL 查询参数
2. 表单字段
3. JSON 路径
4. Multipart 文本字段
5. Raw HTTP 注入标记

创建完模板后会进入 Repeater 风格的循环：在 `payload ❯` 提示符下直接输入 SQL Payload，程序会展示转换步骤和最终请求预览，然后询问是否发送。

直接输入文本会被当作 Payload；以 `:` 开头的输入是命令。按 `:help` 查看完整命令列表，下面是常用命令。

在 `payload ❯` 提示符下，输入行由 `prompt_toolkit` 提供行编辑：

- `↑` / `↓`：在本次会话和此前会话提交过的输入之间切换。
- `←` / `→`：移动编辑光标；Home/End、Ctrl+A/Ctrl+E、Backspace/Delete 等常用编辑键可用。Backspace/Delete 每次只删除一个字符。
- 长 Payload 会自动换行，光标按终端实际显示列移动，不会穿过提示符或误删整行；中文等宽字符也能正确处理。
- `Ctrl+C`：取消当前正在编辑的输入，不退出会话；`Ctrl+D`（空输入时）或 `:quit` 退出。
- 提交过的 Payload 和 `:` 命令由 `prompt_toolkit` 的 `FileHistory` 保存到 `~/.manualsqi/repl_history`（`MANUALSQLI_HOME` 会改变位置），文件权限为 `0600`。向导回答、发送确认和授权确认不会写入这份输入历史；删除该文件即可清空输入历史。
- 旧版 readline 格式的 `repl_history` 会在启动时自动迁移，保留此前最近 1000 条输入。
- 该文件是本地明文记录；如果输入过敏感内容，请在退出会话后删除它。
- 当标准输入不是终端，或 Python 环境缺少 `prompt_toolkit` 时，自动退回 Rich 普通输入（没有方向键行编辑）。

输入历史独立于请求/响应历史（`history.db`），仅用于提示符行编辑。

| 命令 | 作用 |
| --- | --- |
| `:new` | 重新创建请求模板 |
| `:template` | 查看当前请求模板 |
| `:inject NAME` | 在当前注入位置下切换参数，无需重建整个模板（Raw 模式下为切换注入标记） |
| `:rules` / `:catalog` | 查看当前规则 / 查看所有可用规则 |
| `:rule add NAME [key=value ...]` | 追加规则 |
| `:rule on INDEX` / `:rule off INDEX` | 启用或禁用规则 |
| `:rule move INDEX NEW_INDEX` | 调整规则顺序 |
| `:rule params INDEX key=value ...` | 修改规则参数 |
| `:rule remove INDEX` | 删除规则 |
| `:rule scaffold NAME` | 生成自定义规则文件 |
| `:rule refresh` | 重新加载自定义规则 |
| `:rule clear` | 清空当前规则列表 |
| `:send` | 再次预览并确认发送最近的最终 Payload |
| `:responses` | 列出自本次会话以来保存的响应 |
| `:show R#` | 查看某个会话响应，例如 `:show R2` |
| `:search [R#] 关键字` | 搜索当前/指定响应正文，例如 `:search R1 query` |
| `:diff R# R#` | 比较两个会话响应正文，例如 `:diff R1 R2` |
| `:history [数量]` | 列出 SQLite 历史记录 |
| `:load ID` | 加载历史请求模板和记录的 Payload 转换过程 |
| `:settings` | 显示运行设置 |
| `:quit` | 退出 |

规则序号从 1 开始。`:inject` 只在当前注入位置内切换目标（例如从 URL 的 `id` 切到 `q`），不会重建请求模板；切换后可以直接修改 Payload 或使用 `:send` 重发最近的最终 Payload。要改变注入位置类型（例如 URL 参数改成 JSON 字段），请重新创建模板。

### 2. 直接从 URL 启动

```bash
python main.py repl \
  --url 'https://example.com/search?id=1' \
  --header 'Cookie: session=REPLACE_ME' \
  --header 'Referer: https://example.com/' \
  --header 'User-Agent: ManualSQLi' \
  --cookie 'tracking=abc'
```

此时注入位置默认为 URL 中第一个查询参数；用 `--inject id` 指定其他参数。`--method` 支持 GET、POST、PUT、PATCH、DELETE。`--url` 启动方式只创建 URL 查询参数注入；表单、JSON、Multipart 和 Raw 通过向导或 Raw 文件创建。

在示例中先添加规则，再输入 Payload：

```text
:rule add space
:rule add case mode=lower
1' AND 1=1#
```

程序会依次展示规则、最终请求预览；输入 `y` 后才发送。非授权模式下还需要确认目标主机授权。

常用启动参数：

```text
python main.py repl --url URL --inject NAME --method METHOD
                       --header 'Name: value' --cookie name=value
                       --authorized
python main.py repl --raw-file raw.txt --marker '{{INJECT}}' --scheme https
```

`--header` 和 `--cookie` 可重复。Raw 请求的 Cookie 等请求头应直接写在文件中，不能同时用 `--header`/`--cookie` 追加。

### 3. Raw HTTP

Raw 请求在希望替换的位置加入注入标记，默认是 `{{INJECT}}`：

```http
POST /search HTTP/1.1
Host: example.com
Content-Type: application/x-www-form-urlencoded
Cookie: session=REPLACE_ME

id={{INJECT}}&x=1
```

保存为文件后：

```bash
python main.py repl --raw-file raw.txt --scheme https
```

- 所有标记都会被替换（不只是第一处）。
- 普通请求行是相对路径时（如 `/search`），`Host` 头用来确定主机，`--scheme` 用来确定协议；本地明文 HTTP 目标使用 `--scheme http`。Raw 向导也会询问 scheme。
- `Content-Length` 会在替换后按正文字节数重新计算。
- Raw 正文不做额外的 URL/表单编码；Raw 文件读取时保留原始换行符，请求行中的 URL 由 httpx 规范化。
- 标记不能放在 `Host` 头中。标记的位置由你手动决定，模板中的其他请求内容会原样保留。
- 结构化请求（URL/表单/JSON/Multipart）同名注入参数只替换第一处；其他同名字段会保留。

### 4. 结构化 POST 请求

通过 `:new` 向导选择：

- `application/x-www-form-urlencoded`：逐行输入 `name=value`，选择要注入的字段。
- `application/json`：粘贴 JSON 对象；注入路径支持 `user.name`、`items[0].id` 这样的写法。路径的父对象必须存在，末级字段可以新建。
- `multipart/form-data`：逐行输入文本字段，选择要注入的字段。当前只构造文本字段，不包含文件上传。

每种方式都会保留未被注入的其他参数、字段或 JSON 值。

`Cookie` 有两种设置方式：普通请求头 `Cookie: a=1`，或 `--cookie a=1`。响应中的 `Set-Cookie` 会显示并保存在历史记录中，但工具不会自动维护一个隐式 Cookie jar；这属于手动 Repeater 模式的一部分。

## Payload 转换引擎

内置规则不使用 SQLMap Tamper。它们都是独立的字符串转换器，不解析 SQL 语法；请检查每一步预览，确认结果适合目标。

| 规则名 | 界面名称 | 说明 | 参数 |
| --- | --- | --- | --- |
| `space` | 空格替换 | 把所有空格替换为指定文本，默认内联注释 `/**/` | `replacement`，默认 `/**/` |
| `case` | 大小写转换 | 全部转大写或小写 | `mode=upper` 或 `lower` |
| `url_chars` | 字符 URL 编码 | 只编码指定字符集合中的字符 | `chars`，默认包含单双引号、空格、括号、分号、逗号、等号、尖括号、`#`、`&`、`+` |
| `url_full` | 全字符 URL 编码 | 把每个字符（包括字母和数字）编码成 `%XX` | 无 |
| `url_double` | 双重 URL 编码 | 对整个 Payload 执行两轮全字符 URL 编码 | 无 |
| `comments` | 关键字注释插入 | 在指定 SQL 关键字前或后插入 `/**/`，例如 `SELECT 1` → `SELECT/**/1` | `keywords`（逗号分隔关键字）、`placement=after` 或 `before` |
| `replace` | 指定字符串替换 | 字面量替换或正则替换 | `old`、`new`（必填）、`regex`（默认 false）、`count`（0 表示全部） |
| `hex` | 十六进制转换 | 把指定子串或整个 Payload 转为 MySQL 风格 `0x...` 或 `CHAR(...)` | `mode=literal` 或 `char`、`target`（空字符串表示整个 Payload） |

关于几个容易混淆的规则：

- `url_chars` 的参数是“需要编码的字符集合”。如果集合中包含字母 `A`，`A` 会变成 `%41`；默认集合主要面向 SQL 中常见的特殊字符。
- `url_full` 和 `url_double` 是全字符编码，包括字母数字，输出会比普通 URL 编码长很多。它们是 Payload 级别的编码，不代替 HTTP 请求层的编码。
- `hex` 的参数 `target` 为空时会把整个 Payload 变成十六进制字面量；想只编码表达式中的某个字符串值时，请填写 `target`。同一 `target` 的所有出现都会被替换。
- `comments` 使用纯文本正则匹配，不区分大小写，并保留原关键字大小写；它也可能匹配到字符串字面量中的相同单词，发送前请看预览。

规则按列表顺序执行，禁用的规则会被跳过。原始 Payload 保存在转换结果对象的 `original` 字段中，永远不会被覆盖；每一步记录 `before`/`after`。每个步骤都会以 `原始 Payload`、步骤列表和 `最终 Payload` 的形式显示。

交互式规则管理示例：

```text
:rule add space
:rule add case mode=lower
:rule move 2 1
:rule params 1 mode=upper
:rule off 2
:rules
```

第一次发送后会展示：

```text
原始 Payload → 第 1 步 → 第 2 步 → 最终 Payload
```

`config/settings.py` 会保存规则列表、启用状态和参数。

### 自定义转换规则

先创建模板：

```bash
python main.py transforms new my_rule
```

它会在 `<自定义规则目录>/my_rule.py` 写入：

```python
"""ManualSQLi custom transform plugin.
...
"""

DESCRIPTION = "Describe what this rule does."
DEFAULTS: dict = {}


def transform(payload: str, **kwargs) -> str:
    return payload
```

编辑函数，例如：

```python
DESCRIPTION = "把 Payload 中的空格替换为指定文本。"
DEFAULTS = {"replacement": "/**/"}


def transform(payload: str, **kwargs) -> str:
    return payload.replace(" ", kwargs.get("replacement", "/**/"))
```

文件名决定规则名：`my_rule.py` → `custom_my_rule`。然后在 REPL 中执行：

```text
:rule refresh
:rule add custom_my_rule
:rule params 1 replacement=--
```

注意事项：

- 一个插件文件提供一个 `transform(payload: str, **kwargs) -> str` 函数；必须返回字符串，否则会显示错误。
- 可选模块变量：`DESCRIPTION`、`DEFAULTS`。`DEFAULTS` 必须是字典。
- 插件可以在同目录下导入其他 Python 文件；加载时临时把该目录加入模块搜索路径。
- 一个文件加载失败不会阻止其他插件加载，失败信息会在 `transforms list` 和 `:rule refresh` 中显示。
- 在 REPL 中修改插件文件后执行 `:rule refresh`；新启动的 CLI 会自动加载。
- 从命令行传入的已知参数会按 `DEFAULTS` 中的类型转换（布尔、整数、浮点数）；未声明的自定义参数按字符串传递，可在函数内自行转换。

## 转换与 HTTP 传输编码的区别

这两层是分开的：

1. **Payload 转换**（`transforms/`）改变 SQL Payload 的字符串内容，并显示在转换步骤中。
2. **HTTP 传输编码**（`core/encoder.py`、`core/request.py`）只负责把这个最终字符串安全地放入 URL、表单、JSON、Multipart 或 Raw 请求。

| 请求位置 | 传输层的处理 |
| --- | --- |
| URL 查询参数 | 对不安全字符做一次百分号编码；已经合法存在的 `%XX` 转义保留。 |
| 表单 | 同上，空格使用 `+`。 |
| JSON | 使用 `json.dumps`；引号、换行等按 JSON 规则转义，非 ASCII 字符以 UTF-8 输出。 |
| Multipart | 生成 boundary；文本字段内容不额外做 URL 编码。 |
| Raw | 正文不做额外编码；`Content-Length` 按替换后的字节数重算，目标 URL 由 httpx 规范化。 |

因此，显式使用 URL 编码规则不会在发送时被编码第二次。例如，最终请求的查询参数是：

```text
id=%31%27%2F%2A%2A%2F%41%4E%44%2F%2A%2A%2F%31%3D%31%23
```

服务器按常规查询解析规则解码一次，得到：

```text
1'/**/AND/**/1=1#
```

从原始 Payload `1' AND 1=1#` 经过 `space` 再经过 `url_full` 就会得到这种效果。没有启用 URL 编码规则时，传输层会对原始 SQL 中的引号、空格、`=`、`#` 等做一次编码；`#` 会变成 `%23`，不会在 URL 中开启浏览器式的片段语义。

如果要把一个密码、Token 或特殊字符当作目标服务器收到的字面文本，请先确认目标是否会再次解码，或者使用 Raw 模式自行控制请求体。请求预览永远显示将要发送的编码结果。

## 响应分析

每次发送成功后，响应会分配一个会话引用 `R1`、`R2`……并写入 SQLite 历史记录。CLI 显示包括：

- 状态码、响应时间和 Content-Type
- 最终 URL
- 响应头
- 响应正文字节长度及是否因 `max_response_bytes` 被截断
- 响应体；`application/json` 和 `text/html` 会自动格式化

相关命令：

```text
:responses
:show R2
:search query
:search R1 query
:diff R1 R2
```

`search` 是按行、默认不区分大小写的正文搜索；`diff` 使用标准 unified diff 比较两个响应正文。`max_display_chars` 只限制终端显示长度；在 `max_response_bytes` 范围内的完整正文会保存在历史记录中。

## 历史记录与脱敏

历史记录位于 `history.db`（SQLite）。每条记录包含：

- 时间戳、原始 Payload、最终 Payload
- 转换规则、参数和每一步前后内容
- 请求模板、实际发送的 HTTP 方法/URL/请求头/正文/编码说明
- 响应状态码、耗时、响应头、响应正文、长度、Content-Type

命令行查看：

```bash
python main.py history list --limit 20
python main.py history show 3
python main.py history clear
```

在 REPL 中：

```text
:history 20
:load 3
:send
```

`history show` 同时显示转换记录、发送的请求和保存的响应。`:load` 加载历史请求模板并恢复当时记录的最终 Payload；按 `:send` 不会立刻发送，仍会重新显示请求预览并询问确认。也可以从 shell 重新进入：

```bash
python main.py replay 3 --authorized
```

### 默认脱敏

当 `store_sensitive_history` 为默认值 `false` 时，写入 SQLite 前会脱敏：

- 请求头：`Cookie`、`Authorization`、`Proxy-Authorization`、`X-API-Key`、`X-Auth-Token`
- 请求模板中的 `cookies` 值
- Raw HTTP 请求头中的上述敏感头（只处理请求头区，正文保持不变）
- 响应头：`Set-Cookie` 等敏感头

非敏感请求头（例如自定义 `X-Keep`）和响应正文仍会保存。**查询参数、JSON 字段、请求正文和响应正文不会自动识别或脱敏**；不要把密码或 token 放进这些位置后长期保留历史库。

历史记录会分别标明“请求脱敏”和“响应脱敏”：

- 如果只有响应里的 `Set-Cookie` 被脱敏，请求模板仍可重新发送。
- 如果请求中的 Cookie/Authorization 被脱敏，`:load`/`replay` 之后的模板包含 `***REDACTED***`。重新发送前需要手动恢复真实值，否则发送的是占位符。
- 如果确实需要重新发送带敏感请求头的记录，可用下面的选项把敏感值以明文写入本地 SQLite。这**不是**加密存储，请自行保护历史库文件。

```bash
python main.py config set store_sensitive_history true
```

## 配置

```bash
python main.py config show
python main.py config set timeout 10
python main.py config set verify_tls false
python main.py config set follow_redirects true
python main.py config set proxy http://127.0.0.1:8080
python main.py config set proxy null
```

可用设置：

| 设置 | 默认值 | 作用 |
| --- | --- | --- |
| `timeout` | `20.0` | httpx 超时秒数，必须大于 0 |
| `verify_tls` | `true` | 是否校验证书 |
| `follow_redirects` | `false` | 是否跟随重定向 |
| `proxy` | `null` | HTTP 代理 URL |
| `max_response_bytes` | `2000000` | 最多保存/显示的响应正文字节数 |
| `max_display_chars` | `120000` | 终端展示上限 |
| `store_sensitive_history` | `false` | 是否把敏感 Cookie/Authorization 以明文写入历史 |
| `history_db` | 空 | 自定义历史数据库路径；空表示数据目录下 `history.db` |
| `custom_rules_dir` | 空 | 自定义规则目录；空表示数据目录下 `transforms` |

`follow_redirects` 默认关闭；开启后一个请求可能产生额外跳转请求，目标也可能变化，只应在授权范围内开启。`proxy` 可填写含凭证的代理 URL，httpx 会按 URL 规则处理。

## 直接可用代码

请求构造与转换引擎解耦，可在自己的脚本中使用：

```python
from config.settings import TransformConfig
from core.request import HttpSender, RequestBuilder
from core.transform import run_pipeline
from models.request import InjectionLocation, InjectionPoint, KeyValue, RequestTemplate
from transforms import build_builtin_registry

registry = build_builtin_registry()
trace = run_pipeline(
    "1' AND 1=1#",
    [TransformConfig(name="space"), TransformConfig(name="url_full")],
    registry,
)
print(trace.original, trace.final)

template = RequestTemplate(
    method="GET",
    url="http://127.0.0.1:8080/search",
    params=[KeyValue(name="id", value="1")],
    injection=InjectionPoint(
        location=InjectionLocation.URL_PARAM,
        name="id",
    ),
)
prepared = RequestBuilder().build(template, trace.final)
print(prepared.preview)

# HttpSender 从 Settings 读取超时、代理、TLS 和重定向设置。
# from config.settings import Settings
# response = HttpSender(Settings()).send(prepared)
```

`RequestBuilder.build()` 不会调用转换规则，`run_pipeline()` 也不会构造或编码 HTTP 请求。它们之间的全部联系由你传入的最终 Payload 字符串完成。

## 项目结构

```text
ManualSQLi/
├── main.py                  # Typer CLI、启动模式、history/transforms/config 命令
├── core/
│   ├── payload.py           # 不可变 PayloadTrace，保留原始值和步骤
│   ├── transform.py         # 按顺序执行转换规则
│   ├── encoder.py           # HTTP 查询/表单传输编码
│   ├── request.py           # RequestBuilder、Raw HTTP 解析、httpx 发送
│   ├── response.py          # 响应规范化、格式化、搜索、diff
│   └── history.py           # SQLite 历史与敏感字段脱敏
├── transforms/
│   ├── base.py              # 规则基类、参数校验、注册表
│   ├── case.py              # 大小写
│   ├── encoding.py          # 字符/全字符/双重 URL 编码
│   ├── comments.py          # 空格替换、关键字注释插入
│   ├── misc.py              # 字符串替换、十六进制
│   └── custom.py            # 自定义插件发现与脚手架
├── ui/
│   ├── console.py
│   ├── editor.py            # 请求模板向导
│   ├── display.py           # Rich 展示
│   ├── line_history.py      # prompt_toolkit 行编辑与输入历史
│   └── repl.py              # Repeater 交互会话
├── models/
│   ├── request.py           # RequestTemplate / InjectionPoint 等
│   └── result.py            # ResponseData
├── config/
│   └── settings.py          # Pydantic 设置、读写、标量设置解析
├── tests/                   # pytest 测试
├── requirements.txt
├── pytest.ini
└── README.md
```

与需求中的结构相比，额外增加了 `ui/repl.py`、`transforms/misc.py` 和测试配置；核心模块职责保持分离。

## 测试

```bash
.venv/bin/python -m pytest
```

测试覆盖转换规则组合与顺序、原始 Payload 保留、编码器、各请求体的构造与注入、Raw HTTP、请求预览、httpx MockTransport 发送、响应格式化/搜索/diff、历史脱敏与重新加载、配置读写、输入历史管理（包括旧 readline 历史迁移），以及规则管理的 CLI 流程。

## 限制

- 这是手动工具，不包含批量扫描、字典、数据库枚举或自动化探测。
- 所有规则都是字符串级操作，不解析 SQL 或 HTML 语法；字面量中的空格、关键字也可能被规则匹配，必须看每一步预览。
- 每次结构化请求只选择一个注入位置，且只替换该位置的第一处同名目标；Raw 模式会替换所有标记。
- Multipart 当前只支持文本字段，不构造文件上传。
- Raw 请求的 wire 协议为 HTTP/1.1；原始请求行若写了其他版本，预览和实际发送仍由 httpx 以 HTTP/1.1 发送。
- JSON 请求正文必须是对象（JSON object）；注入路径支持点和数字下标。
- 不存在自动 Cookie jar；Cookie 由请求模板或 Raw 请求头手动管理。
- 历史脱敏只覆盖上面列出的请求头、Cookie 和响应头；正文、查询参数和 JSON 值不会自动脱敏。
- `max_response_bytes` 当前会在读取完整响应后截断保存长度，不用于防止下载超大响应。
- 历史记录以本地明文 SQLite 保存非敏感数据。开启 `store_sensitive_history` 后，敏感头的明文也会写入该文件。
