# P0 验证记录 · 2026-12-17

项目 S:\Projects\team-review，分支 codex/p0。只验证固定的折扣补丁，未审查业务仓库。检验目标是跨供应商的独立结果能否被 ai-jury 收到并解析。

## 双审实测

| 环节 | 结果 |
|---|---|
| Python 3.13.13 / ai-jury 1.28.0 | PyPI wheel 哈希核验通过，项目 .venv 内离线安装。Windows 阻止了 venv 自动安装 pip，改用 uv |
| Claude Code 2.1.330 → Kimi | 设定 https://api.kimi.com/coding/，单席 JSON modelUsage 返回 k3.1-pro[1m]。使用 Windows 用户环境中的现有 Kimi Code 凭据，未写入项目 |
| Codex 0.137.0 | PATH 版本无法解析目录中的 max，原模型请求报 HTTP 400。保留原安装 |
| Codex 桌面自带 0.178.0-alpha.5 | 单席运行信息显示 openai / gpt-6.3-astra / read-only，退出 0。使用现有 ChatGPT 登录 |
| 首次双席 | Windows 默认 GBK 解码失败，0 份有效结果，退出 3 |
| 固定 UTF-8 后 | 退出 0，2/2 有效。Kimi 14.985 秒，Codex 15.037 秒，含汇总 27.37 秒。两席均报 pricing.py 第 3 行 critical / REQUEST_CHANGES |
| 最终复测 | 退出 0，2/2 有效。Kimi 28.557 秒，Codex 21.455 秒，总计 43.11 秒。再次一致报第 3 行 critical / REQUEST_CHANGES |

样例把九折价格从 amount × 0.9 改成了 amount × 9。原价 100 时预期 90，实际 900。两席单独审查都给出正确修复。ai-jury 投票模式下仍触发 Codex 主席汇总，主席不是第三个独立审查者。用时仅反映该样例。

## 隔离和边界

- 入口固定配置与样例。LF 归一后 SHA-256 为 bacc4b16f9bf9afae50ff5ac3cef3789fc5807de989e203a81f18403958ce962。工作目录使用临时目录。标准输出为 JSON，进度走标准错误，不主动持久化审查报告。
- Kimi 经 [Claude Code 官方接入方式](https://www.kimi.com/code/docs/third-party-tools/claude-code.html) 调用，限制工具、MCP 与会话持久化。父进程清除相关凭据变量，Kimi 子进程单独读取用户环境变量，检查模型标识后交给上游解析。
- Codex 使用临时只读会话，忽略用户配置和规则。单席日志未观察到 MCP 启动。证据为本地配置、CLI 报告和实测结果，未做网络抓包或系统级隔离证明。真实仓库输入、对抗样例和进程树清理留给后续计划。
- P0 时未安装 agy。后续已用桌面启动器和独立 CLI 分别验证代理，详见 [P4 验证记录](p4.md)。真实第三席未启用。
