# Agent Band · D5.12 · 本地多模型协作

在现有 Agent 会话里规划任务、分配实现和测试、查资料、审查 Git 差异。Windows 本地控制台负责检测、额度和分工，只读监视器显示进度。执行前可以核对接收方及发送范围，写回候选需要单独批准。

[下载当前源码包](https://github.com/710210wan-commits/agent-band/archive/refs/heads/main.zip) · [安装与插件](docs/d5.12.md) · [版本变化](CHANGELOG.md) · [接入指南](docs/d5.3.md) · [运行环境](docs/d5.2.5.md)

## 一句话安装 · Windows x64

发给正在使用的 Agent 即可。

> 帮我安装 https://github.com/710210wan-commits/agent-band 到当前 Agent，完成离线自检，不调用模型。

安装指引供宿主 Agent 使用。将官方 main 源码下载到长期保留的空目录，核对来源，避免覆盖同名目录。按当前宿主执行 `Install-Agent-Band.cmd codex --yes`，其他宿主将 codex 换为 claude、antigravity、kimi 或 gemini。首次安装可能通过 WinGet 安装 Git、uv，并下载 Python 3.13 和锁定依赖。只为指定宿主注册，遇到 preserved 保留原文件并报告。核对退出码、离线 PASS 和技能状态，提示新开会话。安装不会登录、调用模型或发送代码。

自行安装可解压源码，双击 [Install-Agent-Band.cmd](Install-Agent-Band.cmd) 确认后接入检测到的宿主。只选一种分发方式，已有独立版请在原目录升级。

**技能或插件用户**也可以选下面一种方式。已有同名技能时先检查冲突。新开会话后说「初始化 Agent Band 并离线自检」，让技能准备本机引擎。详细步骤见[分发说明](docs/d5.12.md)。

~~~powershell
npx skills@1.11.0 add 710210wan-commits/agent-band -g -a codex --copy --skill agent-band team-review team-quota
~~~

Claude Code 会话中运行以下两条命令。

~~~text
/plugin marketplace add 710210wan-commits/agent-band
/plugin install agent-band@agent-band
~~~

## Windows x64 首次使用

1. 使用独立版时，解压到长期保留、可写的目录。双击 **Start-Agent-Band.cmd** 打开看板，未安装时会提示初始化。缺少 Git 或 uv 时会尝试通过 WinGet 安装。uv 准备 Python 3.13 和锁定依赖。需要联网，不附带模型、客户端、代理或账号。
2. 在「本机环境」查看检测结果。没有模型账号也可完成设置，双击 **Check-Agent-Band.cmd** 运行离线模拟审查。看到 PASS 表示本地运行环境正常，真实账号需另行验证。
3. Codex 用户新开会话。Claude Code、Antigravity、Gemini CLI、Kimi CLI 用户运行 **Connect-Agent-Band.cmd**，查看将接入的宿主和已有技能，确认后新开会话。仅安装技能不会使宿主成为可派单的模型。
4. 在干净的目标 Git 仓库里试一句「用 `$agent-band` 分析这个项目的测试依赖，先列修改范围，暂不派单」。如需实际开发，先在「协作分工」检查席位。双击 **Watch-Agent-Band.cmd** 查看进度，回原会话确认操作。

<details>
<summary>查看首次设置页面（模拟未登录状态）</summary>

![未配置账号时的安装指引和技能状态](docs/first-run.png)

</details>

### 选择第一个任务

| 想做什么 | 怎么开始 | 条件 |
|---|---|---|
| 只试安装 | [离线自检](Check-Agent-Band.cmd) | 固定合成样例，不需模型登录 |
| 确认模型能否回复 | [本机环境 → 真实试跑](docs/d5.11.md) | 按席确认，仅发固定短句，可能计费。支持 Kimi、Gemini、Codex |
| 分析依赖和规划 | [项目规划](docs/d5.9.md) | 本地分析不调用模型。下载包本身没有 Git 历史，请选已提交的 Git 项目 |
| 分工开发 | [工作流](docs/d5.8.md) · [分批集成](docs/d5.10.md) | 可用 Kimi、宿主 Gemini 或已配置的外接模型。写入检查点前需让目标仓库忽略 `.local/` |
| 开发语言 | [验证环境](docs/d5.5.md) | Python、JavaScript、TypeScript 或 .NET Framework C#，每批一种语言 |
| 检索资料 | [调研编排](docs/d5.6.2.md) | 仅分享获准的公开问题和网址。主 Agent 复核证据 |
| 审查真实改动 | `$team-review` | 默认 Codex + 通过签名 Claude Code 调用的 Kimi Code。可选宿主 Gemini 三审 |
| 查额度和换型号 | `$team-quota` 或 `$agent-band gui` | 额度按服务可读数据展示。未知不等于耗尽 |

**数据边界**　真实调用会把预览范围内的内容发给对应提供方。宿主 Gemini 没有系统级只读隔离。不要分享 `.local`、看板启动链接、密钥、登录文件或含个人信息的 Git 历史。使用外接接口前核对服务地址和模型。

### 安装、升级与排障

- 已有 Git、uv 的用户可在工具目录用 PowerShell 执行以下两条命令。第一条会安装依赖和缺失的 Codex 技能，第二条离线自检，不启动浏览器。

~~~powershell
.\Setup-Agent-Band.cmd --yes
.\Check-Agent-Band.cmd --yes
~~~

- 从 v0.2.0 升级时，优先在原工具目录更新源码，再运行 Setup-Agent-Band.cmd 补装新增的 `$agent-band`。已存在的同名技能会被保留。若提示 preserved，检查路径和自定义内容，详见[接入指南](docs/d5.3.md)。
- 未检测到开发席时，可在[接入中心](docs/d5.2.md)添加 OpenAI 兼容接口、DeepSeek、Qwen、Ollama。Kimi CLI 和 Gemini CLI 当前仅检测安装。独立登录、账号额度和推理支持详见[首次设置](docs/d5.2.5.md)。
- 安装失败时检查 WinGet、Git、uv 和网络。装好工具后重开终端。不要把已有虚拟环境搬到另一目录。Git 版本、技能安装、账号登录和模型可用性是独立检查项。

[协作预设](docs/d5.1.md) · [能力档案](docs/d5.4.md) · [统一调度](docs/d5.7.md) · [已有文件修改](docs/d4.md) · [任务恢复](docs/d3.md)

## Git 差异审查

在目标仓库根目录打开 Codex，按需选一种。

| 输入 | 范围 |
|---|---|
| `$team-review` | 只审暂存区。暂存区为空就停止 |
| `$team-review working` | 相对 HEAD 的暂存与未暂存差异，不含未跟踪文件 |
| `$team-review branch main deep` | 从 main 与 HEAD 的共同祖先到 HEAD，追加匿名互评和验证 |
| `$team-review trio` | 暂存区三审，第三席为宿主机 Gemini 4 Neon High |
| `$team-review working deep trio` | 工作区三审，追加匿名互评和验证 |

任何范围都能在末尾加 `deep`。仅显式调用，不会自动提交、修复或发布。真实调用会将批准的差异发送给 OpenAI 和 Kimi Code。仅在已授权的可信仓库内使用。[$team-review 规则](skills/team-review/SKILL.md) · [本仓库与临时仓库实测](docs/p3.md)

## 可选第三席 · Antigravity

**仅对可信补丁显式使用 trio。** 默认双审不访问 Google。指定 `trio` 时，宿主机 agy 使用现有登录把同一份差异发给 Google，型号固定为 `gemini-4-neon-high`。深度模式还会交换匿名审查意见。每次调用独立选择，不保存偏好。普通双审不依赖 agy。

**宿主机没有系统级只读隔离。** agy 可能访问文件和网络，勿用于不可信 PR。仅在真实三审中，运行器逐席检查配置、可用性和权限告警，接受已核对的 agy 隔离告警。其他席位出现告警时中止。双审和模拟保留上游 `--strict`。三审仍使用 `--strict-config`、`--sandbox`、权限拒绝规则、临时空目录和进程数限制。只允许已核对的 60 项启动清单，出现工具事件、拒绝提示、身份异常或无有效首轮结果时不计票。事后检查无法撤销工具行为。

桌面端按需运行 `%USERPROFILE%\Desktop\Start-Antigravity-Proxy.cmd`，无需常驻。独立 CLI 优先使用本项目 `.local\agy.exe` 1.5.32，校验指纹。回环代理端口跟随 Windows 系统设置，也可在「本机环境」指定。不复制令牌，不新增登录，不回退到直连或 API。Google 预检失败时保留原双审并标记三审未完成。检查登录和代理后再决定是否重新发起。[安装说明](docs/p4.md) · [宿主机三审实测](docs/host-trio.md)

P4.5 的直接回环对照继续保留。P4.6 新增 `bridge`，在同一临时 AppContainer 内运行签名 Node 和客户端，经匿名管道将 Google OAuth 域名的 CONNECT 请求交给宿主过滤器，再走本机代理。已验证 HTTPS，容器内官方 CLI 的凭据库访问仍被拒绝。不会复制宿主令牌、另开登录或切换付费 API。普通双审不运行这些诊断。[P4.5 隔离对照](docs/p4.5.md) · [P4.6 实测和依赖](docs/p4.6.md)

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -I -X utf8 scripts/agy.py status
# 查询临时 ACP 新会话的模型，与合成探针的固定模型分列。不开推理回合
& $py -I -X utf8 scripts/agy.py default-model
# 直接回环对照及代理诊断。需要普通 Windows 用户会话与约 450 MB 临时空间
# 两项仅诊断隔离环境，预期返回 3。宿主机三审使用独立的权限检查
& $py -I -X utf8 scripts/agy.py isolation
& $py -I -X utf8 scripts/agy.py bridge
& $py -I -X utf8 scripts/quota.py
# 仅模拟流程，不进行模型调用
& $py -I -X utf8 scripts/review.py --trio --mock --report --scope staged
# 固定合成请求，消耗 Google 额度。严格隔离探针仍拒绝非空工具清单，返回 3
& $py -I -X utf8 scripts/agy.py probe
```

使用初始化程序安装后，若缺少用户级技能，可在「本机环境」补装。若当前会话的技能清单未刷新，新开会话输入 `$team-review`。独立安装器自动绑定本机路径。插件版使用固定引擎目录，避免在同一宿主重复注册。

只卸载 P3 入口时，核对用户级目录仅有 SKILL.md 和 agents\openai.yaml，移除该目录即可。保留其他技能、CLI、登录、仓库和共用的 .venv。若整个工具退役，才考虑移除工具仓库的隔离环境。P3 无新增运行依赖。

命令行也可在下方审查命令上追加 `--report`，直接查看中文证据清单，去掉 `| ConvertFrom-Json`。清单中的外语字段来自模型。完整中文结论需要当前会话核对实际代码与反例。仅首轮独立审查计票，同组意见保留各自证据，单席高风险问题同样展示。无法映射的行标为待核实。最多展示 32 组候选和 32 条验证意见，超限时返回未完成。只要快照过期就重新预览。

## P2 并行审查

[本仓库实测记录](docs/p2.md) 包含真实补丁、失败阶段和人工复核结论。

从工具仓库根目录运行。以下命令先在本仓库做离线预演。可把 `$repo` 换为其他可信仓库的绝对路径。没有暂存改动时只返回空结果。

```powershell
$py = '.\.venv\Scripts\python.exe'
$repo = (Get-Location).Path
$scope = @('--repo', $repo, '--scope', 'staged')
$preview = & $py -I -X utf8 scripts/review.py @scope --mock | ConvertFrom-Json
$preview.snapshot
```

先检查文件清单与实际补丁，确认允许发送给 Kimi Code 和 OpenAI。如需宿主机三审，确认还允许发给 Google 并信任差异内容，在预演和实审的 `@scope` 后都追加 `--trio`。模拟模式只验证流程。真实审查需按下文设置桌面版 CLI、登录所选服务并明确传入同一份快照的 SHA-256。

```powershell
$result = & $py -I -X utf8 scripts/review.py @scope --live --mode deep --sha256 $preview.snapshot.sha256 | ConvertFrom-Json
$result | Select-Object status, exit_code, duration_s, issues
$result.phases | Format-Table phase, agent, ok, duration_s, error_code
$result.report.reviewers | Format-Table name, verdict, counts_as_review, abstention_cause
$result.report.findings | Format-Table reviewer, file, line, severity, claim
$result.report.verdicts | Format-Table file, line, status, reasoning
```

| 模式 | 正常完成时的阶段 | 总时限 |
|---|---|---|
| normal（默认） | Kimi 和 Codex 并行独审，Codex 汇总，共 3 次 | 300 秒 |
| deep | 双席独审、匿名互评、Codex 验证及汇总，共 6 次 | 600 秒 |
| normal + trio | 三席独审、Codex 汇总，共 4 次 | 300 秒 |
| deep + trio | 三席独审、匿名互评、Codex 验证及汇总，共 8 次 | 600 秒 |

总时限不含登录预检和审查前后查额度。无自动重试。只统计首轮独立票，双审要求 2/2，三审要求 3/3。第二轮与主席均不增加票数。汇总结果不代表测试通过。模型输出按不可信数据处理，不执行返回的命令。

审查进程从空目录启动，stdin 接收同一份检查过的补丁。只加载本工具配置，保留脱敏，不启用结果缓存及额外上下文。Windows 使用独立 Job Object，取消或超时清理本次进程树。任何查询警告都写到 stderr，审查输出走 stdout。

| 退出码 | 含义 |
|---|---|
| 0 | complete 表示审查流程完成，仍需看具体意见。mock 仅为模拟，empty 表示无差异 |
| 2 | 快照、指纹、运行环境或配置阻断 |
| 3 | 结果不完整，如席位不足、某阶段失败、范围变化或结果过期 |
| 124 / 130 | 总时限到期 / 取消 |

## P1.5 查看额度

在 Codex 输入 `$team-quota`。独立版移动工具目录时请核对已安装的技能路径。PowerShell 也可从项目根目录运行。

```powershell
if (-not $env:CODEX_APP_RUNTIME_CLI_PATH) {
    $pkg = Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1
    if ($pkg) { $env:CODEX_APP_RUNTIME_CLI_PATH = Join-Path $pkg.InstallLocation 'app\resources\codex.exe' }
}
.\.venv\Scripts\python.exe -I -X utf8 scripts/quota.py
.\.venv\Scripts\python.exe -I -X utf8 scripts/quota.py --json
```

- 独立查询并行读取三家共享额度、窗口、采样和重置时间，统一显示北京时间。不发代码，不发起模型推理。Codex 使用桌面版 ChatGPT 登录，Kimi Code 使用 Windows 用户环境中的 MOONSHOT_API_KEY，Antigravity 只取官方 `agy usage --json` 的 Gemini 额度池。独立查询可加 `--dual-only` 仅查 Codex 和 Kimi。普通双审不查询 Google，指定 trio 才在审查前后查询 Google。
- `--live` 审查前后自动刷新，提示写到 stderr，审查 JSON 保留在 stdout。低于 20% 提醒，等于 20% 不提醒。不会自动换模型或阻止审查。模拟、配置验证、空补丁、指纹不符都不查额度。
- JSON 中各服务的 status 为 ok、partial、unknown 或 not_connected。只展示实际返回的窗口，不补造 5 小时或周额度。过期或无法验证的窗口显示未知，单个服务失败不影响另一家。不会持久化配额或账户原始响应。
- 这是按需查询。共享池还受其他客户端和服务端更新延迟影响，前后差值不能直接归因于本次审查。Kimi 用量接口可能变化，详见 [配额来源及限制](docs/p1.md#配额可行性)。

## P1 本地预览

在工具仓库根目录运行，`--repo` 可换成其他可信 Git 仓库根目录。只输出文件名、基线、字节数、未跟踪数和 SHA-256，不调用模型。

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -I -X utf8 scripts/snapshot.py --repo .
& $py -I -X utf8 scripts/snapshot.py --repo . --scope working
& $py -I -X utf8 scripts/snapshot.py --repo . --scope branch --base main
```

| 范围 | 内容 |
|---|---|
| staged（默认） | HEAD 对暂存区，保留部分暂存边界 |
| working | HEAD 对已跟踪文件的当前内容，含已暂存和未暂存变化 |
| branch | 本地指定提交与 HEAD 的唯一共同基线到 HEAD，排除未提交变化 |

未跟踪文件只计数，忽略项不计。必须有 HEAD，不拉取远端。重命名拆为删除与新增，连同删除行和上下文检查。二进制、子模块、敏感路径、疑似凭据、非 UTF-8 和超过 128 KiB 的补丁均整份阻断。Git 原始输出另有 2 MiB 上限。检测是启发式的，无法识别所有机密。禁用外部 diff 和 textconv。working 若在索引中发现子模块（包括未修改的子模块），或读取时需要 clean 或 process 过滤器（例如 Git LFS），会阻断预览，可改用 staged 或 branch 审查普通文件。仍需信任本机 Git 和仓库配置。

## P1 用 team-review 自测

先用 `--mock` 离线查看范围，再决定是否将该补丁发给 Kimi Code 和 OpenAI。实际执行时用下方的桌面 CLI 配置。以下示例针对当前暂存区。

```powershell
& $py -I -X utf8 scripts/probe.py --self --mock
$digest = Read-Host '输入刚才预览的完整 SHA-256'
& $py -I -X utf8 scripts/probe.py --self --live --sha256 $digest
```

两条命令可同时加上相同的 `--scope branch --base main`。没有差异时只输出空摘要，指纹变化时停止。自测始终定位到工具所在仓库，不接收外部仓库路径。探针在临时目录传递同一份补丁给 ai-jury，退出时清理。正式审查使用上面的 review.py。

[P1 实测和配额可行性](docs/p1.md)

## P0 固定样例与环境

在本项目根目录打开 PowerShell。已创建的 .venv 可直接使用。

```powershell
.\.venv\Scripts\python.exe -I -X utf8 scripts/probe.py --validate
.\.venv\Scripts\python.exe -I -X utf8 scripts/probe.py --mock
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

下列命令发送固定的折扣示例给 Kimi Code 和 OpenAI，消耗相应额度。通常有两次独立审查和一次 Codex 汇总。使用你本机已登录的 Codex 桌面版和现有的 Windows 用户级 MOONSHOT_API_KEY。请勿把凭据写入项目。

```powershell
$pkg = Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1
if ($pkg) { $env:CODEX_APP_RUNTIME_CLI_PATH = Join-Path $pkg.InstallLocation 'app\resources\codex.exe' }
.\.venv\Scripts\python.exe -I -X utf8 scripts/probe.py --live
```

只统计 reviewers 中 role 为 panelist 且 counts_as_review 为 true 的记录。预期两席均标出 pricing.py 第 3 行。退出码 0 表示完成审查，具体意见看 verdict。退出码 3 表示有效结果不足。禁止将 mock 当成实际结论。

## 重建本地环境

需要 Python 3.13、uv 以及原有 CLI。项目锁定 ai-jury wheel 哈希，使用 uv 选择解释器并通过标准库创建无 pip 环境。

```powershell
uv run --no-project --python 3.13 python -I -m venv --without-pip .venv
uv pip install --python .venv\Scripts\python.exe --require-hashes -r requirements.lock
```

使用 scripts/probe.py 启动。它在当前进程注册 Kimi 身份和专用适配器，直接运行裸 jury 命令不能复现这个配置。升级 CLI 或 ai-jury 后需复跑。

[实测与限制](docs/compatibility.md) · [计划](docs/superpowers/plans/2026-12-17-team-review.md) · [设计](docs/superpowers/specs/2026-12-17-team-review.md) · [上游 MIT 声明](docs/ai-jury-LICENSE.txt)
