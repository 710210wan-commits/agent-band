# Objective
用标准库 unittest 为 Agent Band 的并行派单规则独立编写回归测试。

# Why
独立验证任务冲突、单席缺席及调度顺序，避免按实现细节反推期望值。

# Scope
只新增 tests/test_wave.py。不实现调度器，不修改现有测试、配置或依赖。

# Files to inspect
主控提供接口。测试从 scripts.wave 导入 select_wave。基线没有此模块，另一席独立实现。测试由项目根目录 discover 运行。

# Implementation guidance
建议接口 `select_wave(jobs, available) -> list[str]`。jobs 是按优先级排列的已就绪任务列表，每项含唯一字符串 id、worker 和非空 writes 列表。worker 仅为 kimi 或 gemini。available 是本轮已授权且可用的 worker 名集合。writes 已由主控校验为仓库相对文件路径，正斜线分隔，无路径穿越、目录、通配符、别名或链接。输入合法性由主控负责。

按输入顺序贪心选择，跳过不可用、同一 worker 已入选、与已选写集有任一路径 casefold 后相同的任务。跳过的任务不占用 worker 或文件。返回入选 id，最多两个，保留顺序，不修改输入。

# Constraints
只回传一个标准 unified diff，以 diff --git 开头，新增文件以 /dev/null 为旧路径。保持 UTF-8 和 LF。禁止读写宿主文件、调用工具、执行命令、联网、转派、提交或推送。遇到契约冲突只返回 BLOCKED 和具体问题。

# Acceptance criteria
覆盖空队列、无授权、仅一席、两种先后顺序、同一 worker 重复、跨任务多路径中仅一处大小写冲突、被跳过后可继续选择、输入不变。只检查公开行为，不读取环境或调用 CLI。

# Validation
由主控核对补丁和路径后执行 `.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_wave.py -v`，再跑完整 discover。不得声称已运行。

# Final report
成功仅交付 tests/test_wave.py 的补丁。无附加文字。
