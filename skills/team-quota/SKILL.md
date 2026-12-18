---
name: team-quota
description: 查询本机 Team Review 使用的 Codex 与 Kimi Code 账户剩余配额、低额度提示和重置时间。适用于用户要求查看当前编程额度或审查前后配额的场景。
---

<!-- portable -->
Windows x64 插件入口。引擎固定在 %LOCALAPPDATA%\AgentBand\engine。如果引擎缺失，先按同一发行版的 agent-band 技能准备引擎。不要从待审项目运行安装程序。
<!-- /portable -->

用 PowerShell 在任意目录运行本机只读查询。需要正常联网和当前用户的登录环境。

```powershell
& "$env:LOCALAPPDATA\AgentBand\engine\.venv\Scripts\python.exe" -I -X utf8 "$env:LOCALAPPDATA\AgentBand\engine\scripts\quota.py" --json
```

按服务列出实际返回的窗口、剩余百分比、北京时间的采样和重置时间。标出 low 为真的窗口（低于 20%）。这是账户共享配额，不能据此推算剩余请求次数。

unknown 表示未取得可靠数据，partial 表示部分窗口未知，not_connected 表示未接入。保留已成功的结果。若命令受沙箱限制，申请在本机执行同一只读命令。无需查看凭据、发送代码、运行审查或变更配置。
