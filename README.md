# Agent Band v0.2.0 · 本地多模型协作

**已实现交叉审查、额度查询和可恢复的 Python 开发任务。** 在 Windows 上用 Codex 和 Kimi 并行审查同一份 Git 差异，可选 Gemini 4 Neon High。保留 `$team-review` 和 `$team-quota` 入口。开发模式可把已提交的功能说明拆为实现和测试两项，单独重派，隔离验证后显式批准新增文件。

[D3 开发和恢复](docs/d3.md) · [版本记录](CHANGELOG.md) · [D2 实跑和候选补丁](docs/d2.md) · [D1 离线调度与基准](docs/d1.md) · [第二阶段方案](docs/orchestrator.md) · [宿主机三审实测](docs/host-trio.md)

## 首次使用

Windows x64、Python 3.13、uv、Git。在仓库根目录用 PowerShell 离线模拟一次审查。安装依赖需联网，模拟不调用模型。

```powershell
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe --require-hashes -r requirements.lock
.\.venv\Scripts\python.exe -I -X utf8 scripts/probe.py --mock
```

实审需要已登录的 Codex 桌面 CLI、Claude Code 和 Kimi Code 凭据。Google 第三席单独配置。仓库不附带账号、CLI、代理启动器或技能安装。安装技能时，把复制到用户目录的两份 SKILL.md 中的工具路径改为自己的绝对路径，目标仓库路径另传。隔离诊断另有固定的 Node 指纹，见 [P4.6](docs/p4.6.md)。

公开历史从 v0.1.0 快照开始。早期实测记录中的短提交号只在原始开发仓库有效。新克隆可用上面的固定样例，或在有暂存改动的仓库中预演。

## 使用方式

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

桌面端按需运行 `%USERPROFILE%\Desktop\Start-Antigravity-Proxy.cmd`，无需常驻。独立 CLI 使用本项目 `.local\agy.exe` 1.5.32，校验指纹及当前代理 `127.0.0.1:7897`。不复制令牌，不新增登录，不回退到直连或 API。Google 预检失败时保留原双审并标记三审未完成。检查登录和代理后再决定是否重新发起。[安装说明](docs/p4.md) · [宿主机三审实测](docs/host-trio.md)

P4.5 的直接回环对照继续保留。P4.6 新增 `bridge`，在同一临时 AppContainer 内运行签名 Node 和客户端，经匿名管道将 Google OAuth 域名的 CONNECT 请求交给宿主过滤器，再走 7897。已验证 HTTPS，容器内官方 CLI 的凭据库访问仍被拒绝。不会复制宿主令牌、另开登录或切换付费 API。普通双审不运行这些诊断。[P4.5 隔离对照](docs/p4.5.md) · [P4.6 实测和依赖](docs/p4.6.md)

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

用户级技能需单独安装。若当前会话的技能清单未刷新，新开会话输入 `$team-review`。将用户目录副本中的占位符替换为可信工具仓库绝对路径。模板使用 `<AGENT_BAND_HOME>` 的虚拟环境和脚本。重装时先确认目标目录不存在，再把 `skills\team-review` 复制到 `%USERPROFILE%\.codex\skills\team-review`。移动工具后同步更新两份技能路径。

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

在 Codex 输入 `$team-quota`。先将技能模板中的工具路径占位符替换为实际安装目录，模板标记为 `<AGENT_BAND_HOME>`。移动仓库时同步更新 Skill 路径。PowerShell 也可从项目根目录运行。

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
$env:CODEX_APP_RUNTIME_CLI_PATH = Join-Path $pkg.InstallLocation 'app\resources\codex.exe'
.\.venv\Scripts\python.exe -I -X utf8 scripts/probe.py --live
```

只统计 reviewers 中 role 为 panelist 且 counts_as_review 为 true 的记录。预期两席均标出 pricing.py 第 3 行。退出码 0 表示完成审查，具体意见看 verdict。退出码 3 表示有效结果不足。禁止将 mock 当成实际结论。

## 重建本地环境

需要 Python 3.13、uv 以及原有 CLI。项目锁定 ai-jury wheel 哈希，使用 uv 创建无 pip 环境。

```powershell
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe --require-hashes -r requirements.lock
```

使用 scripts/probe.py 启动。它在当前进程注册 Kimi 身份和专用适配器，直接运行裸 jury 命令不能复现这个配置。升级 CLI 或 ai-jury 后需复跑。

[实测与限制](docs/compatibility.md) · [计划](docs/superpowers/plans/2026-12-17-team-review.md) · [设计](docs/superpowers/specs/2026-12-17-team-review.md) · [上游 MIT 声明](docs/ai-jury-LICENSE.txt)
