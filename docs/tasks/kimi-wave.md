# Objective
为 Agent Band 新增一个纯函数，确定本轮可并行执行的开发任务。

# Why
两个模型同时编辑相同文件会造成合并冲突。先确定互斥规则，再接入真实模型。

# Scope
只新增 scripts/wave.py。禁止修改其他文件、配置或依赖。

# Files to inspect
由主控确认基线无 scripts/wave.py。这是独立 Python 3.13 模块，本任务所需上下文全部在下节。

# Implementation guidance
建议接口 `select_wave(jobs, available) -> list[str]`。jobs 是按优先级排列的已就绪任务列表，每项含唯一字符串 id、worker 和非空 writes 列表。worker 仅为 kimi 或 gemini。available 是本轮已授权且可用的 worker 名集合。writes 已由主控校验为仓库相对文件路径，正斜线分隔，无路径穿越、目录、通配符、别名或链接。输入合法性由主控负责。

按输入顺序贪心选择，跳过不可用、同一 worker 已入选、与已选写集有任一路径 casefold 后相同的任务。跳过的任务不占用 worker 或文件。返回入选 id，最多两个，保留顺序，不修改输入。

# Constraints
只回传一个标准 unified diff，以 diff --git 开头，新增文件以 /dev/null 为旧路径。保持 UTF-8 和 LF。禁止读写宿主文件、调用工具、执行命令、联网、转派、提交或推送。遇到契约冲突只返回 BLOCKED 和具体问题。

# Acceptance criteria
空队列返回空。若 Kimi 先写 src/A.py，Gemini 写 src/a.py 的任务跳过，随后 Gemini 写 tests/test_a.py 的任务仍可入选。单席不可用时保留另一席。

# Validation
由主控核对补丁和路径后执行 `.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_wave.py -v`，再跑完整 discover。不得声称已运行。

# Final report
成功仅交付 scripts/wave.py 的补丁。无附加文字。
