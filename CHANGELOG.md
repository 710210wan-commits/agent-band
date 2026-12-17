# Agent Band 版本记录

## v0.1.0 · 2026-12-17

首个公开快照，保留 Team Review 入口。此前各阶段的短提交号仅供原开发仓库查证。

- **P0–P1**　锁定 ai-jury 1.28.0，支持暂存区、工作区和分支差异，发送前核对 SHA-256。[范围和实测](docs/p1.md)
- **P1.5**　按需读取 Codex、Kimi 和 Antigravity 额度窗口。审查前后按参与服务刷新，未知值单列。
- **P2–P3**　默认双审，可选匿名互评，保留每席证据和失败状态。提供手动调用的 Codex 技能与中文报告。[验证记录](docs/p3.md)
- **P4–P4.6 及宿主机三审**　沿用已有代理和登录，显式选择 Gemini 4 Neon High。Windows AppContainer 内凭据仍不可用，宿主机模式只用于可信补丁。[限制和实测](docs/host-trio.md)
- **第二阶段预研**　[开发编排方案](docs/orchestrator.md)与两份任务样例。尚无自动派单、改码或合并功能。

### 分享边界

发布源码和文档。运行目录、凭据、CLI 二进制、个人启动器、私有 Git 历史不属于发布内容。第三方许可见 [ai-jury 许可](docs/ai-jury-LICENSE.txt)，仅适用于对应第三方内容。
