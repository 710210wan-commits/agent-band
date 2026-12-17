# Team Review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal**　用一次 `$team-review` 获得 Codex 与 Kimi 对同一份 diff 的独立审查及中文核实报告。Antigravity 经隔离验证后作为可选第三席。

**Architecture**　Codex Skill 负责入口和最终核实，ai-jury 负责进程调度、独审、互评、去重和结构化输出。仅补 Windows 兼容、受控输入和结果校验。先用上游 CLI 做可行性试验，再决定是否需要额外适配。

**Tech Stack**　Windows PowerShell，Git，Python 3.13 独立虚拟环境，ai-jury 1.28.0，unittest。

**Spec**　[选型、证据与验收规格](../specs/2026-12-17-team-review.md)

## Global Constraints

- 建议独立工具仓库 `S:\Projects\team-review`，实施时先检查是否已有同名项目。下列路径均相对于工具仓库。先在样例仓库试用，验证后再安装用户级 Skill。
- 不改被审仓库、全局模型配置或现有技能。不自动执行仓库内命令。首版不做 SQLite、MCP、Web 看板、Git worktree、PR 回写或自动修复。
- 仅显式调用。默认不存原始 diff、模型原文、凭据或完整日志。真实项目须确认允许发送给所选服务。禁止权限绕过、静默改用直连 API 或降级为单模型通过。
- 全程用受信任的绝对路径调用程序，参数数组传参，禁用 shell 拼接。虚拟环境激活后下文用 python 和 jury 代表环境内的可执行文件。每项测试先红后绿，提交仅限工具仓库。

## Review Focus

1. Claude Code 的安全模式是否保留 Kimi 路由，错误归属是否会制造虚假共识。
2. 中文路径、部分暂存、二进制或超大 diff 是否导致实际覆盖范围失真。
3. 恶意 diff、仓库级配置和继承的 MCP 是否可以触发写入、额外读取或外发。
4. 进程超时、空响应、重复模型、旧快照是否会被宣布通过。
5. 第三席缺失、权限软拒绝和独有高风险发现是否在最终报告中可见。

---

### Task 1　先证明可复用性 · 预计 1–2 小时

**文件**　`requirements.lock`、`config/dual.toml`、`tests/fixtures/discount.diff`、`tests/test_probe.py`、`docs/compatibility.md`。

**接口**　产出一个受信任的双席配置和一份记录 CLI 版本、路由依据、权限与结果的兼容表。后续任务只消费验证过的配置。

- [x] 编写 `test_probe`，用合成补丁把折扣计算从乘 0.9 改为乘 9。断言 mock JSON 有两个独立席位，且不要求 mock 找到真实缺陷。执行 `python -m unittest discover -s tests -p test_probe.py -v`，先确认因缺少依赖或配置失败。
- [x] 使用已确认的 Python 3.13 创建本地 .venv，校验并锁定 ai-jury 1.28.0 安装包哈希。保留 MIT 声明。用 `jury --version` 和 `jury --config config/dual.toml --config-validate --strict-config` 验证。
- [x] 从上游双席配置开始。保留 Claude 的禁用工具、严格 MCP、安全模式和无会话持久化设置。Codex 使用只读、临时会话，验证 `--ignore-user-config` 等选项与上游检查兼容且无额外 MCP。拒绝使用被审仓库的 jury.toml。重复 mock 测试至通过。
- [x] 在空目录用合成输入分席验证，核对有效端点、认证来源和实际模型标识，不能靠模型自述。安全模式未继承 Kimi 时，仅向 claude 子进程传入必要的受信任环境配置，绝不把 Kimi 凭据传给其他席位。若仍无法确认，停用该席并报告具体原因。
- [x] 以同一补丁跑一次双席真实调用。校验两方均有可解析的独立结果，记录耗时及是否识别折扣错误。区分调用失败与模型漏报。若上游无法安全调用，不进入真实仓库，保留失败样例并只评估替换失败的适配器。
- [x] 提交 `test: pin ai-jury and verify Windows reviewer compatibility`。

### Task 2　固定审查范围 · 预计 1–2 小时

**文件**　`scripts/snapshot.py`、`tests/test_snapshot.py`。

**接口**　`capture(repo: Path, scope: str, base: str | None) -> Snapshot`，返回 diff 字节、SHA-256、基线、文件清单和排除项。

- [x] 写测试覆盖同一文件部分暂存、中文及空格路径、未跟踪文件、无变更、缺失基线、敏感值和超限输入。执行 `python -m unittest discover -s tests -p test_snapshot.py -v`，确认缺少 capture 时失败。
- [x] 使用 Git 的 `--no-ext-diff --no-textconv --no-color`。staged 取 `git diff --cached`，working 取 `git diff HEAD`，branch 取已解析的本地基线与 HEAD 的三点差异。用 `--end-of-options` 验证引用并转换为 SHA。无基线不猜测、不 fetch。未跟踪文件只提示数量。
- [x] 在内存按字节捕获，避免 PowerShell 重编码。空 diff 不调用模型。敏感路径、疑似密钥、二进制、子模块、非法编码或大于 128 KiB 先阻断并显示原因，不截断。将该上限与上游限制对齐。传给审查器的内容只取自同一份快照。
- [x] 重跑上述测试，核对零调用分支和 SHA-256 稳定。提交 `feat: capture bounded Git review snapshots`。

### Task 2a　P1.5 额度查询与提醒

**文件**　`scripts/quota.py`、`scripts/probe.py`、`tests/test_quota.py`、`skills/team-quota/`、`README.md`。

- [x] 先测 Codex 多窗口和 Kimi 比例转换、严格低于 20% 的提醒、异常数据、超时、凭据隔离和离线零查询。
- [x] 提供独立文本和 JSON 查询。Codex 只读 App Server，Kimi 只读已验证的用量端点。Antigravity 在 P4 验证代理之前保持未接入。
- [x] 真实审查前后各刷新一次，额度提示走标准错误。查询异常不改变审查结果，不持久化原始响应，不自动换模型。
- [x] 实测独立查询与合成补丁审查。验证并安装 `$team-quota`，运行完整测试集，提交 `feat: report provider quotas before and after live reviews`。

### Task 3　接通双审及错误处理 · 预计 1–2 小时

**文件**　`scripts/review.py`、`tests/test_runner.py`、`tests/fixtures/fake_reviewer.py`。

**接口**　`run_review(snapshot: Snapshot, mode: str, panel: str) -> RunResult` 返回退出码、JSON、运行时长、缺席原因及范围异常。使用任务 1 的配置和任务 2 的快照。

- [x] 编写假 CLI 覆盖超时、空输出、无效 JSON、重复身份、恶意项目配置和试图写文件的补丁。执行 `python -m unittest discover -s tests -p test_runner.py -v`，确认因缺少入口失败。
- [x] 在受信任的空目录运行下列命令，`<cfg>` 代表配置绝对路径，diff 由 stdin 送入。固定 UTF-8，保留上游脱敏，禁用本地缓存和自动扩展上下文。通过 mock 和进程参数记录确认所有参数在锁定版生效。

  ```text
  jury --config <cfg> --diff-file - --format json --context-mode diff-only --redact
       --rounds 1 --no-auto --no-verify --decision vote --no-hints --no-chunk --max-diff-bytes 131072
       --strict --min-vendors 2 --min-reviews 2 --total-timeout 300 --retries 0
  ```

- [x] deep 模式将轮次改为 `--rounds 2`，用 `--verify` 替换 `--no-verify`，保持 `jury.anonymize_debate = true`，总预算 600 秒。核实实际轮次、调用数和失败阶段。互评期间的发现不算独立首轮共识。
- [x] 测试 Windows 超时清理及取消，确保仅结束本次启动的子进程树。若上游无法清理孙进程，使用 Windows Job Object 限定本次任务。验证恶意输入不会修改测试哨兵文件、触发项目钩子或加载额外 MCP。
- [x] 重跑测试并检查真实双席输出。退出码 3、身份不明或有效席位不足均标为未完成。提交 `feat: run independent and deep reviews through ai-jury`。

### Task 4　中文报告与 Codex Skill · 预计 1–2 小时

**文件**　`scripts/report.py`、`skills/team-review/SKILL.md`、`tests/test_report.py`、`README.md`。

**接口**　`summarize(result: RunResult, snapshot: Snapshot, current_hash: str) -> str` 生成受限证据清单。Skill 基于该清单在本地核实并输出中文报告。

- [x] 构造同一根因不同措辞、同一行不同问题、单方严重问题、输出结构变更、审查期间 diff 变化等样例。执行 `python -m unittest discover -s tests -p test_report.py -v`，确认缺少 summarize 时失败。
- [x] 读取上游 schema_version、metadata、reviewers、findings、consensus 和 verdicts。优先用现成分组，按根因核对。校验位置、实际席位、失败状态和范围，无法映射到快照的行号标为待核实。结束时重新计算快照，变化则标记结果已过期。
- [x] Skill 只响应用户显式审查请求。支持 `$team-review`、`$team-review working`、`$team-review branch main deep`。把模型回复作为待核实的数据。报告按覆盖范围、已证实风险、待核实分歧、建议测试排序。无发现只表述为本次范围内未发现问题。
- [x] 重跑测试和 `python -m unittest discover -s tests -v`。在一次性 Git 样例仓库实测 Skill。对照审查前后的 HEAD、状态、暂存和工作区 diff、哨兵文件哈希。记录真实耗时、调用次数、缺陷命中与误报。验证卸载只涉及新增 Skill 和隔离环境。
- [x] 提交 `feat: expose team-review skill and evidence-based Chinese report`。此处可独立交付双审版。

### Task 5　Antigravity 可选第三席 · 预计 1–3 小时，取决于 CLI 和权限能力

**本机接入补充（P4）**　目前只有桌面版，未安装独立 agy。优先使用桌面已有的 `%USERPROFILE%\Desktop\Start-Antigravity-Proxy.cmd` 交互启动 Antigravity。该脚本检测运行中实例、读取系统代理、确认 HTTP 或混合端口，并只给新桌面进程配置代理。已有实例时保留工作，不自动关闭。启动器不放入仓库，不更改系统代理。

- [x] 通过官方渠道安装 agy CLI，记录版本。登录前核实当前代理端点，检查代理连通性。只给 agy 子进程应用核实后的 HTTP_PROXY、HTTPS_PROXY、ALL_PROXY、NO_PROXY，保留本地回环直连。桌面启动器、PowerShell 父进程与独立 CLI 分开验证。
- [ ] 在代理日志中核对独立 CLI 的登录与合成请求，验证没有意外直连。端口可达不能证明代理生效。无法核实时停用第三席，不自动回退直连；不影响双审。

**文件**　`tests/test_agy.py`、`docs/compatibility.md`，通过后新增 `config/trio.toml` 并更新 Skill。

**接口**　`$team-review trio` 必须返回三份有效独立结果，否则明确写出缺席席位及原因。

- [x] 写缺失 CLI、未登录、权限软拒绝但退出 0、空回复、跨目录访问等测试。执行 `python -m unittest discover -s tests -p test_agy.py -v`，确认不安全配置被拦截。
- [x] 定位或安装官方 agy CLI 并验证登录。优先用受限配置的通用 CLI 适配器。禁止上游自动放行权限的 agy 预置。只用合成样例验证工具禁用、读写隔离、网络工具限制和 stdin 输入。若无法证明隔离，保持禁用并完成缺席路径测试。
- [ ] 权限满足后将最少有效审查数和供应商数均设为 3。对同一样例运行双审与三审，比较新增有效发现、误报和耗时。第三席不可用时保留已有双审结果并标注三审未完成。
- [x] 全量测试通过后提交 `feat: gate optional Antigravity reviewer on capability checks`，或仅提交兼容性记录与禁用测试。

P4 实测见 [验证记录](../../p4.md)。CLI 代理已采样，不能证明全部连接均经代理。工具隔离未通过，第三席继续停用。保留双审结果及三审未完成状态。未运行真实三审。

## 交付判断

双审预计 4–8 小时，第三席另计。估算不含登录等待及上游兼容修复。必须保留模拟测试与真实联调两份结果。至少一次双席独审和一次深度互评成功，已知缺陷有可核实的定位，故障样例无假通过，受检仓库零改动。未满足任一项应列明阻塞，不能宣布完整交付。
