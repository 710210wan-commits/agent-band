# 第二阶段 · 让 Kimi 和 Gemini 参与开发

2026-12-18 · Windows 原生环境。[D1 离线调度](d1.md)、[D2 固定任务实跑](d2.md) 和 [D3 可恢复任务](d3.md) 已接入。当前开发范围为新增独立的 Python 标准库模块和测试。

## 一次开发怎么跑

以本仓库新增“选择下一批可并行的任务”为例。先让 Codex 定义 `select_wave(jobs, available)` 的输入、输出、冲突规则和验收标准。它不先写实现。

| 同一轮 | 收到的内容 | 交付物 |
|---|---|---|
| [Kimi 实现任务](tasks/kimi-wave.md) | 接口、冲突规则、允许新增的文件 | scripts/wave.py 补丁 |
| [Gemini 测试任务](tasks/gemini-wave.md) | 同一份契约，不给 Kimi 的答案 | tests/test_wave.py 补丁 |
| Codex 主控 | 同一基线、任务列表和验收标准 | 并行准备独立反例，核对两份补丁，跑测试并解释结果 |

两份补丁各自基于同一个提交。主控先检查测试能否抓住已知错误实现，例如忽略 Windows 大小写冲突。仅因缺少模块而导入失败不能证明测试有效。再组合正式实现和测试，跑定向测试、完整回归和最终差异审查。失败仅重派相关任务。用户看到改了什么、证据、耗时、哪些项未完成和可撤销的补丁。

## 为什么复用任务格式，先换 Windows 执行层

核对 [Augani/agent-orchestrator](https://github.com/Augani/agent-orchestrator/tree/8d9b897c49500e8e1b54ec8028352544db95618d) 的固定版本 `8d9b897`。源码存放于本地忽略目录，未安装插件。核验结果如下。

| 上游能力 | 本机证据与选择 |
|---|---|
| [任务契约](https://github.com/Augani/agent-orchestrator/blob/8d9b897c49500e8e1b54ec8028352544db95618d/plugins/agent-orchestrator/skills/orchestrate-cli-agents/references/task-contract.md) | 复用九个标题、验收要求、问题回传和审查关卡。单独提取上游 [validate_task_packet](https://github.com/Augani/agent-orchestrator/blob/8d9b897c49500e8e1b54ec8028352544db95618d/plugins/agent-orchestrator/scripts/cli_agent_job.py#L900-L916) 与标题常量离线验证，两份样例通过。删掉 Validation 后两份都被拒。这里只验证了结构。 |
| [Python 运行器](https://github.com/Augani/agent-orchestrator/blob/8d9b897c49500e8e1b54ec8028352544db95618d/plugins/agent-orchestrator/scripts/cli_agent_job.py#L9) | 原生 Windows Python 3.13 执行 profiles，在第 9 行报 `ModuleNotFoundError: No module named 'fcntl'`。另有 flock、killpg、进程组和可执行脚本假设。仅换锁仍需移植进程管理。 |
| [内置命令](https://github.com/Augani/agent-orchestrator/blob/8d9b897c49500e8e1b54ec8028352544db95618d/plugins/agent-orchestrator/scripts/cli_agent_job.py#L381-L429) 与 [自定义适配器](https://github.com/Augani/agent-orchestrator/blob/8d9b897c49500e8e1b54ec8028352544db95618d/plugins/agent-orchestrator/skills/orchestrate-cli-agents/references/adapter-config.md) | 内置 Kimi Code 调用 kimi / kimi-cli，Gemini 调用 gemini auto_edit。本机分别需要 claude.exe 和 agy.exe。自定义 argv 和 stdin 可对接包装器，但无法单独解决 Windows 启动问题。 |

建议先在现有 Python 项目增加小型任务执行层，保留任务格式和独立适配器。若将来需要上游仪表盘、多会话恢复，再评估移植进程层。WSL 会额外跨越 Windows 凭据、代理、路径和进程边界，当前不迁移登录。无需另装 Kimi CLI 或 Gemini CLI。

## 模型接入边界

- **Codex**　当前会话拆任务、排序、决定接口、验证和整合。避免再启动一个模型重复做主控。需要独立审查时使用现有桌面 CLI 审查会话。
- **Kimi**　沿用 [Claude Code 子进程](../scripts/kimi_child.py) 的 Kimi Code 地址、子进程凭据和 `modelUsage` 校验，固定 `k3.1-pro[1m]`。开发模式另建固定参数入口，保留禁工具、禁 MCP、无会话持久化、stdin 和最小环境。替换仅适用于审查的系统提示，禁止接收任务提供的任意 CLI 参数。
- **Gemini**　仅在明确授权的可信任务中启用 [agy](../scripts/agy.py)，固定 `gemini-4-neon-high`。复用已有 Google 登录、和桌面启动器一致的本地代理、二进制校验、路由证据和工具事件检测。无登录或代理异常就标缺席。禁直连回退、换模型或新增登录。宿主机没有系统级只读保证，事后检测无法撤销工具行为。见[三审限制](host-trio.md)。
- **保留审查协议**　[HostAgy](../scripts/host_agy.py) 和 [双审配置](../config/dual.toml) 继续只处理审查。开发补丁走独立解析器。开发授权与审查授权分开。不能把作者自审当独立背书，报告单列作者、交叉验证者和测试证据。

## 如何并行又能回退

1. **固定输入**　从干净的 Git 提交起步。主控生成任务 ID、依赖、明确读写文件、基线、验收和超时。只发送必要的已检查片段与契约。预览按服务列出发送内容，摘要绑定基线、正文、允许文件、模型和路由。范围变化重新预览。复用 [快照检查](../scripts/snapshot.py)，对新增上下文也做单独敏感信息检查。
2. **派单**　默认每个服务一个任务，首批最多两个外部任务。依赖未完成或写集有交叉就排队。小改动和同一文件强耦合改动由单人完成。大功能可按 API 和 UI 分配，接口先冻结。写域与依赖由主控核实。文件名忽略大小写，拒绝路径穿越、链接、重解析点和别名。模型只返回补丁或阻塞原因。
3. **控制消耗**　按已授权服务读取 [quota](../scripts/quota.py)，沿用低于 20% 提醒，未知不当作充足或耗尽。优先切小上下文，单次超时后保留已成功任务。需要替换服务时重新确认数据范围。先用简单规则，后续按同类任务首轮通过率、返工次数、P50 耗时和调用次数调分工。
4. **校验和集成**　主控在一次性副本中检查文件白名单、大小、基线、模式变更及补丁可应用性。禁二进制、链接、重命名、子模块和超范围改动。测试代码也先审后跑，限制凭据、网络和进程树。副本或 worktree 仅隔开文件，不能代替系统沙箱。通过后再复核目标状态，生成组合补丁，默认不改用户工作区、不提交、不推送。
5. **复核**　先跑确定性测试，按风险追加现有 `$team-review`。默认双审，宿主机三审继续显式选择。记录每项任务状态、模型、摘要、退出码、耗时和验证结果到本地忽略目录，不保存凭据和原始服务响应。取消时终止本次进程树。过期结果不重用。

## 实施顺序

| 里程碑 | 可验证结果 |
|---|---|
| D0 · 预研 | 确认上游原生 Windows 阻点。两份示例契约通过结构验证，未运行开发模型。 |
| D1 · 离线调度 | [运行说明](d1.md)。用两个假客户端验证依赖、写冲突、配额未知、授权范围、超时和过期。用同一组延时任务对比串行、并行耗时。 |
| D2 · 本仓库真实试点 | 明确启用宿主机后并行发送上面两份任务，各一次。验证模型身份、补丁边界、错误实现失败、正确实现通过、完整测试通过、原工作区不变。记录各席耗时和返工。 |
| D3 · 受控集成 | 支持单任务重派、断点恢复、应用前再确认基线和审查结果。用相同难度样本对比单模型与协作的端到端耗时、缺陷和消耗，收益稳定后再启用更大并发。 |
| D4 · 已有文件协作 | [限定源码、分工与实测](d4.md)。在写回前直接双审隔离验证通过的候选，主控核实结论。 |

**D3 使用边界。** 已支持单任务重派、恢复和受控应用，见 [D3 实测与命令](d3.md)。暂不启用后台常驻、自动合并或额外登录。
