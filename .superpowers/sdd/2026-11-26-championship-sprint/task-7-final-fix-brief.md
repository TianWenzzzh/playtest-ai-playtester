# Task 7 终审修复批次

工作树：`D:\AI游戏比赛\repo-upload-safety`，branch `fix/upload-safety-1123`，BASE `157941ec35d525adea1d2d53ce5e4485492567e2`。
绑定规格：`docs/superpowers/specs/2026-11-26-championship-sprint-design.md`。
终审依据：`task-7-final-review.md`，当前判定 `SPEC_COMPLIANCE=FAIL / CODE_QUALITY=CHANGES_REQUIRED / P0=0 P1=3 P2=1`。

## 全局约束

- 只修下列四项，不改无关代码、文档、格式或依赖。
- 不 commit/push/deploy/publish/正式提交，不读凭据，不联网，不调用真实模型。
- 不派子代理。实现、测试、自审都由本 implementer 完成。
- 严格 TDD：先加回归测试并保存 RED 日志/真实 RC，确认失败来自目标缺陷；再最小修复，保存 GREEN 日志/真实 RC。
- 使用 `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe`。
- 日志写入本目录，统一前缀 `task-7-final-fix-*`；复合命令自己保存真实 RC，不把管道末端 RC 当被测命令 RC。
- 不运行 full/release；最终 full 由 controller 在所有写入停止后执行。

## P1-1：上传 worker 保留动作轨迹

生产位置：`playtest/upload.py` 的 `_isolated_trial()` worker 输出白名单（当前约 536-538 行）。

修复：把 `list(result.action_trace)` 加入 worker JSON payload，保持 recorder row 原形状，不额外推进浏览器。

测试：在 `tests/m10_analyze.py` 增加无浏览器回归：
1. 临时游戏目录含 `index.html`。
2. 构造带一条真实形状 `action_trace` 的 `EpisodeResult`。
3. 只 mock `playtest.agent.run_episode`、`playtest.env.shutdown_browser`、`playtest.upload._reap_children`，调用真实 `_isolated_trial()`。
4. 对 worker payload 做真实 `json.dumps/json.loads` 往返恢复 `SimpleNamespace`。
5. 用合法 behavior evidence 调用真实 `analyze_game()`，断言 prompt 含该动作、`accepted=1/rejected=0`。
6. 保留现有 `test_reject_behavior_without_trace`，空轨迹仍必须拒绝。

## P1-2：分析器错误脱敏

生产位置：`playtest/analyze.py` 的 `data is None` 降级分支（当前约 89-94 行）。

修复：degrade_reason 只允许安全分类。`HTTPError <三位状态>...` 归一为 `HTTP <状态>`；其他错误统一 `LLMClient`；无 last_error 时保留固定安全文本“模型返回无法解析”。不得截断或展示原始 body/异常消息。可在 analyzer 内用一个小 regex helper，不为这一处引入跨模块抽象。

测试：在 `tests/m10_analyze.py` 增加：
- fake client 返回 None，`stat.last_error = "HTTPError 401: <合成 marker>"`，断言 `degrade_reason == "HTTP 401"`，marker 不在 degrade_reason 或 `render_report_md()`。
- 非 HTTP 异常消息含 marker 时，degrade_reason 为 `LLMClient`，marker 不进入报告。
- 现有无 last_error 的解析失败测试继续通过。

## P1-3：补丁只能写 staged 受信源文件

生产位置：`playtest/fixer.py` 的 `apply_patch()` 与 `fix()`。

修复：
- `apply_patch()` 接收必需的 `allowed_paths: set[str]`，`fix()` 传入 `set(sources)`（`stage_sources()` 的可信相对路径键）。
- 写入前要求 path 是非空字符串、POSIX 相对路径；拒绝绝对路径、盘符/冒号、反斜杠、NUL、空段、`.`、`..`。
- path 必须逐字属于 allowed_paths。
- resolve 后目标必须仍在 `staged.resolve()` 内且为文件，然后才读取/写入。
- 更新 `tests/m2_fix.py` 的直接 `apply_patch()` 调用，传入 `set(srcs)`。

测试：在 `tests/m12_fix_benchmark.py` 的纯逻辑安全测试中增加：
- staged 内合法嵌套源文件可修改（正对照）。
- `../../outside.txt`、绝对路径、反斜杠、Windows 盘符、空段、`.` 段、未列入 allowed_paths 的 staged 内文件均拒绝。
- 每个负例都断言 staged 外文件字节不变。
- 真实 `fix()` 路径回归：fake proposer 返回 `../../outside.txt`，只 mock `rerun_defect/regression`；断言抛 `ValueError`、外部文件字节不变、原始游戏不变、浏览器重跑/回归未被调用。

## P2-1：回放预算语义诚实化

生产位置：`playtest/trace.py` 的 `replay()` / `_classify()`，`playtest/ui.py` 的超时展示。

修复：
- deadline 在 `replay()` 函数入口创建，初始化计入预算。
- 初始化后检查预算；超时不再执行动作。
- 动作循环仍只在边界协作式检查，不声称可中断同步 `env.step()`。
- `replayed` 明确要求 `not timed_out`。
- `_classify()` 的超时 claim 改成“预算从初始化开始，在动作边界协作式检查，初始化或单步调用可能超过该预算”。
- UI 改成“回放超过 N 秒预算，动作循环已停止；初始化或单步调用可能超过该预算，这份记录未完成验证。”删除“总回放时间”“已中止”的硬保证措辞。

测试：在 `tests/m10_analyze.py`：
- 更新现有动作边界超时测试的 monotonic 序列以覆盖新增初始化后检查，仍断言只执行第一个动作。
- 新增初始化耗尽预算测试：fake env 的 reset 推进 fake clock 超过预算，断言零动作、`timed_out=True`、`replayed=False`。
- 增加 `do_replay()` 超时文案测试，mock `_pw` 返回超时 verification，断言新文案存在且“总回放时间”“已中止”不存在。

## 完成与报告

依次运行并保存日志/RC：
1. RED：`tests/m10_analyze.py`、`tests/m12_fix_benchmark.py`（可分别运行；失败必须来自新增断言）。
2. GREEN：`tests/m10_analyze.py`、`tests/m11_evidence.py`、`tests/m12_fix_benchmark.py`、`tests/m2_fix.py`。
3. `git diff --check`。
4. 自审四项 diff，确认没有无关改动。

报告写入 `task-7-final-fix-report.md`，包含：每项根因、RED/GREEN 命令与真实 RC、修改文件、测试读数、已知限制。聊天只返回状态、测试摘要和 concerns。
