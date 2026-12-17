# 本地多模型交叉审查 · 选型与验收规格

调研日期 2026-12-17。目标是通过 Codex Skill 调用已有 CLI，在 Windows 上审查一份固定的 Git diff。先交付审查报告，开发、修复和合并留在后续阶段。

## 开源项目比较

| 项目 | 能复用的部分 | 本轮判断 |
|---|---|---|
| [ai-jury](https://github.com/berkayturanci/ai-jury/tree/v1.28.0) | MIT，Python 3.11+，内置 Codex Skill、并行审查、互评、脱敏、JSON 和模拟模式 | 首选。复用发布版，先做兼容性验证 |
| [MultiAgentCouncil](https://github.com/aboots/MultiAgentCouncil) | MIT，支持 Codex、Claude Code、agy，强调独立审查 | 要求 Linux、macOS 或 WSL。当前优先原生 Windows |
| [agent-rack](https://github.com/lakpriya1s/agent-rack) | MIT，MCP 的 agent_review 提供结构化审查 | 若以后需要多个客户端共用服务再评估。当前不引入 MCP |
| [Agent Orchestrator](https://github.com/Augani/agent-orchestrator) | MIT，Codex 主控、多个 CLI、任务状态和隔离工作区 | 更适合下一阶段并行开发 |

已查阅 ai-jury 发布源码，其余三项按仓库说明和 GitHub 元数据比较。未执行候选项目。首选依据是所需能力和改造量，尚无本机真实模型成功率数据。

## 影响选型的证据

- 锁定 [v1.28.0](https://github.com/berkayturanci/ai-jury/releases/tag/v1.28.0)，commit `e25a9d7d108a194684113324610af19e86bc68a4`。本次从 GitHub codeload 按该 SHA 下载的源码 ZIP 的 SHA-256 为 `AB04705398B1FDFC41602C4E779ABECFDA88DA8B050650B294BE2B3A26BDB69A`。仅用于识别这份 ZIP，不能用来校验 PyPI wheel。
- [上游 Skill](https://github.com/berkayturanci/ai-jury/blob/v1.28.0/skills/ai-jury/SKILL.md) 已覆盖 Git diff、PR 和报告。保留其命令协议，收窄入口，只开放本地审查。[Windows 测试范围](https://github.com/berkayturanci/ai-jury/blob/v1.28.0/README.md#windows) 仅证明离线模拟流程。
- [默认配置](https://github.com/berkayturanci/ai-jury/blob/v1.28.0/src/ai_jury/config.py#L157-L243) 把 claude 标为 anthropic。本机 Claude Code 指向 api.kimi.com，不能据此确认实际模型。用受控样例核对安全模式下的有效路由。不能证明时停用该席，不能静默走另一个供应商。
- [CLI 适配器](https://github.com/berkayturanci/ai-jury/blob/v1.28.0/src/ai_jury/adapters.py) 支持 stdin 和隔离工作目录。Codex 的只读沙箱仍需核查 MCP 和配置继承。临时目录本身无法限制绝对路径访问。
- 上游预置 agy 使用 `--dangerously-skip-permissions`，本方案禁用该预置。[Google 无界面模式](https://antigravity.google/docs/cli/headless/) 说明权限被拒仍可能退出 0。需单独校验权限、结构化内容和退出码。

## 使用约定

- 在项目内显式调用 `$team-review`。默认只看暂存区。支持 `$team-review working` 和 `$team-review branch main`。输出先列基线、文件数、diff 指纹、排除项、实际参与者与缺席原因。
- 默认 Codex CLI 和 Claude Code → Kimi 各自独审一轮。当前 Codex 会话核对证据、写中文结论，不计作第三票。指定 `deep` 才开第二轮匿名互评和验证，指定 `trio` 才请求第三席。三个 CLI 不自动等于三个独立模型。
- 每条问题写明严重度、文件和行号、触发条件、后果、证据、修复建议、来源。无法核实的单方发现保留为待核实。报告分开写审查完整性和代码风险，不能用多数票抹去少数意见。
- 默认仅处理允许向对应模型服务发送的代码。实际代码可能离开电脑。禁止自动发布、修复、提交和切换供应商。发现敏感文件或疑似密钥先阻断，脱敏只是第二道防线。
- 验收要求双审真实跑通，三审有独立状态。出现单席超时、模型不明、结果损坏、diff 变化或范围丢失时，不能报告完整通过。前后仓库、暂存区和受检文件保持一致。
