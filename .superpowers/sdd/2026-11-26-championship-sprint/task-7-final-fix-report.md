# Task 7 终审修复批次报告

## 结论

本批 P1-1、P1-2、P1-3、P2-1 已按约束完成 TDD 修复。指定 GREEN 矩阵与 `git diff --check` 均为真实 RC=0。

- 工作树：`D:\AI游戏比赛\repo-upload-safety`
- branch：`fix/upload-safety-1123`
- 起始 HEAD / BASE：`157941ec35d525adea1d2d53ce5e4485492567e2`
- 所有测试命令工作目录均为上述工作树。
- Python 环境：`PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe`
- 本批未 commit/push/deploy/publish，未联网，未调用真实模型，未读取凭据，未运行 full/release。
- 本报告不宣称 final full 或独立终审已通过；final full 仍由 controller 在全部写入停止后执行。

## 修改文件

仅修改 brief 点名文件：

- `playtest/upload.py`
- `playtest/analyze.py`
- `playtest/fixer.py`
- `playtest/trace.py`
- `playtest/ui.py`
- `tests/m10_analyze.py`
- `tests/m12_fix_benchmark.py`
- `tests/m2_fix.py`

证据日志与 RC 均写入 `.superpowers/sdd/2026-11-26-championship-sprint/`，前缀 `task-7-final-fix-*`。工作树原有 Task 7 候选改动保留；本批没有改动其他生产、测试或文档文件。

## P1-1：上传 worker 保留动作轨迹

### 根因

`_isolated_trial()` 的 worker JSON 字段白名单遗漏 `action_trace`。父进程用 `SimpleNamespace(**json.loads(...))` 恢复后没有该属性，`analyze_game()` 因而向模型发送空轨迹，合法 behavior evidence 被拒绝。

### 最小修复

在 worker payload 中增加 `report["action_trace"] = list(result.action_trace)`，不改变 recorder row 形状，不额外推进浏览器。

### 回归测试

新增 `test_upload_worker_json_roundtrip_preserves_behavior_evidence()`：

1. 临时目录只含 `index.html`。
2. 使用真实 `EpisodeResult` 和一条完整真实形状 recorder row。
3. 仅 mock `playtest.agent.run_episode`、`playtest.env.shutdown_browser`、`playtest.upload._reap_children`，执行真实 `_isolated_trial()`。
4. 对 worker payload 做真实 `json.dumps/json.loads` 往返并恢复 `SimpleNamespace`。
5. 断言轨迹逐字保留；调用真实 `analyze_game()` 后，合法 behavior evidence 为 `accepted=1/rejected=0`，prompt 含 `ArrowRight`。
6. 既有 `test_reject_behavior_without_trace()` 保留并继续通过，空轨迹仍拒绝。

### RED / GREEN

- RED：完整 m10 首条新增回归在恢复对象上抛 `AttributeError: ... has no attribute 'action_trace'`，RC=1。
- GREEN：新增测试通过，完整 m10 RC=0。

## P1-2：分析器错误脱敏

### 根因

`data is None` 降级分支直接把 `stat.last_error` 截断 120 字后写入 `degrade_reason`。截断不是脱敏，HTTP body 或异常消息会进入报告 Markdown。

### 最小修复

在 analyzer 内增加 `_safe_degrade_reason()`：

- `HTTPError <三位状态>...` 归一为 `HTTP <状态>`。
- 其他非空错误统一为 `LLMClient`。
- 无 `last_error` 时保留固定文本 `模型返回无法解析`。
- 不返回、不截断、不展示原始 body 或异常消息。

### 回归测试

- `test_degraded_http_error_redacts_raw_body()`：合成 `HTTPError 401: SYNTHETIC_HTTP_BODY_MARKER`，断言 `HTTP 401` 且 marker 不在原因或报告。
- `test_degraded_non_http_error_redacts_exception_message()`：合成 `ConnectionError: SYNTHETIC_EXCEPTION_MARKER`，断言 `LLMClient` 且 marker 不进入报告。
- `test_degraded_on_complete_none()` 增加固定安全文本断言。

### RED / GREEN

- RED：HTTP 用例实际返回原始错误而不是 `HTTP 401`，RC=1；非 HTTP 用例单独运行实际返回原始异常消息而不是 `LLMClient`，RC=1。
- GREEN：两用例及无错误解析失败用例均通过，完整 m10 RC=0。

## P1-3：补丁只能写 staged 受信源文件

### 根因

`apply_patch()` 直接把模型可控 `patch["path"]` 拼到 staged 路径并读取/写入，没有路径语法、白名单或 resolve 后包含关系校验。真实 `fix()` 路径因此允许 `../../outside.txt` 覆盖外部文件。

### 最小修复

- `apply_patch()` 增加必需参数 `allowed_paths: set[str]`。
- `fix()` 传入 `set(sources)`，即 `stage_sources()` 的可信相对路径键。
- 写入前要求 path 为非空字符串、POSIX 相对路径；拒绝绝对路径、冒号/盘符、反斜杠、NUL、空段、`.`、`..`。
- path 必须逐字属于 `allowed_paths`。
- resolve 后必须仍在 `staged.resolve()` 内且为文件，才读取/写入。
- `tests/m2_fix.py` 的直接调用更新为 `set(srcs)`。

### 回归测试

- 正对照：staged 内合法嵌套 `js/nested/game.js` 可修改，并断言字节从 `before` 变为 `after`。
- 负控：`../../outside.txt`、绝对路径、反斜杠、Windows 盘符、空段、`.` 段、未列入白名单的 staged 文件、空字符串、`.`、`..`、NUL、非字符串均拒绝。
- 每个负例都断言外部 `outside.txt` 保持 `OUTSIDE_BEFORE`，并断言 staged 内受信文件与未列入文件字节不变。
- 真实 `fix()` 回归：fake proposer 返回 `../../outside.txt`，只 mock `rerun_defect/regression`；断言抛 `ValueError`、外部文件字节不变、原始游戏不变、浏览器重跑/回归未调用。

### RED / GREEN

- RED：完整 m12 中白名单 API 尚不存在，新增直接调用为 TypeError；真实 `fix()` 越界用例失败于 `ValueError not raised`，RC=1。
- 独立修复前探针调用旧 `apply_patch()`，实测外部字节 `BEFORE -> AFTER`，打印 `REPRODUCED: external bytes changed BEFORE -> AFTER`，RC=0。该探针用于复现缺陷，不是修复通过证据。
- GREEN：m12 Safety 5 tests OK；完整 m12 21 tests OK；m2 真实修复闭环通过，RC 均为 0。

## P2-1：回放预算语义诚实化

### 根因

deadline 在 reset、持久状态注入、reboot 和初始读取之后才创建，初始化未计入预算；动作循环无法中断同步 `env.step()`，但分类与 UI 使用“总截止时间”“已中止”等硬保证措辞。

### 最小修复

- deadline 在 `replay()` 入口创建。
- 初始化后检查预算，超时不再执行动作。
- 动作循环仍只在边界协作式检查，不声称可中断同步调用。
- `replayed` 明确包含 `not timed_out`。
- 分类 claim 改为预算从初始化开始、动作边界协作式检查、初始化或单步可能超预算。
- UI 删除“总回放时间”“已中止”，使用 brief 指定诚实文案。

### 回归测试

- 更新动作边界超时测试 monotonic 序列为 `[0, 0, 0, 121]`，覆盖入口、初始化后、动作前、动作后检查，仍只执行第一个动作。
- 新增初始化耗尽预算测试：fake clock 在 reset 中从 0 推进到 121，断言零动作、`timed_out=True`、`replayed=False`。
- 新增 `do_replay()` 文案测试：仅 mock `_pw` 返回超时 verification，断言新文案存在且“总回放时间”“已中止”不存在。

### RED / GREEN

- RED：UI 用例命中旧“总回放时间”措辞，RC=1；初始化用例单独运行失败于 `env.calls == ["reset"]`，实测仍执行动作，RC=1。
- GREEN：三个回放用例均通过，完整 m10 RC=0。

## 命令与真实 RC

以下命令均使用指定 Python 环境；日志/RC 文件名省略共同目录与前缀。

### RED

| 命令 | 实测 | RC | 证据 |
|---|---|---:|---|
| `../.venv/Scripts/python.exe tests/m10_analyze.py` | 首条新增 worker 轨迹回归失败 | 1 | `task-7-final-fix-red-m10.log/.rc` |
| `../.venv/Scripts/python.exe tests/m12_fix_benchmark.py` | 21 tests，1 failure / 13 errors，均为新增安全回归 | 1 | `task-7-final-fix-red-m12.log/.rc` |
| `python -c` 运行两条 analyzer 脱敏测试 | HTTP 原始错误泄露断言失败 | 1 | `task-7-final-fix-red-m10-errors.log/.rc` |
| `python -c` 运行非 HTTP 脱敏测试 | 原始异常消息泄露断言失败 | 1 | `task-7-final-fix-red-m10-non-http.log/.rc` |
| `python -c` 运行回放 UI/初始化测试 | 旧 UI 硬保证措辞断言失败 | 1 | `task-7-final-fix-red-m10-replay.log/.rc` |
| `python -c` 单独运行初始化预算测试 | 初始化超预算后仍执行动作 | 1 | `task-7-final-fix-red-m10-init.log/.rc` |
| `python -c` 复现旧补丁越界 | 外部文件字节实际被改写 | 0 | `task-7-final-fix-red-patch-escape.log/.rc` |

### GREEN

| 命令 | 实测 | RC | 证据 |
|---|---|---:|---|
| `../.venv/Scripts/python.exe tests/m10_analyze.py` | 51 PASS，4 Linux-only NOT_RUN，`m10_analyze: PASS` | 0 | `task-7-final-fix-green-m10.log/.rc` |
| `../.venv/Scripts/python.exe tests/m11_evidence.py` | 16 PASS，`m11_evidence: PASS` | 0 | `task-7-final-fix-green-m11.log/.rc` |
| `../.venv/Scripts/python.exe tests/m12_fix_benchmark.py` | 21 tests，OK | 0 | `task-7-final-fix-green-m12.log/.rc` |
| `../.venv/Scripts/python.exe tests/m2_fix.py` | 33 项 PASS，`M2 修复闭环全部通过` | 0 | `task-7-final-fix-green-m2.log/.rc` |
| `git diff --check` | 无输出 | 0 | `task-7-final-fix-diff-check.log/.rc` |

定向 GREEN 另存 `task-7-final-fix-green-targeted.log/.rc`：m10 新增/保留回归 8 PASS，m12 Safety 5 tests OK，RC=0。

## 自审

- P1-1：worker 只新增真实 `action_trace` 序列化；JSON 往返后的合法 behavior 正例与空轨迹负例均有实测。
- P1-2：降级原因只接受固定分类；HTTP 与非 HTTP marker 均未进入 `degrade_reason` 或报告。
- P1-3：生产代码与全部直接调用均使用必需白名单；合法嵌套正例可写，12 类路径负例均拒绝且断言外部字节不变；真实 `fix()` 在浏览器验证前拒绝越界。
- P2-1：入口 deadline、初始化后检查、动作边界检查、`not timed_out` 与诚实分类/UI 文案均已接通。
- `apply_patch()` 全仓调用搜索仅剩生产定义、`fix()` 和两处测试调用，全部传白名单。
- `git diff --check` RC=0；未发现本批引入的无关文件改动。

## 已知限制与 concerns

1. 本机为 Windows，m10 的 4 个 Linux-only 测试为 NOT_RUN；不能替代目标 Linux 的 subreaper/seccomp 验收。
2. 未运行 full/release，最终 source digest 配对与全量认证由 controller 执行。
3. 未调用真实模型；P1-2 使用合成 marker，未读取真实端点错误响应。
4. P2-1 按 brief 采用诚实语义，不实现硬中断；同步 reset/step 仍可能超过预算，文案已明确披露。
5. m10 日志保留两条既有 Gradio 6 参数迁移 UserWarning，不是测试失败，本批未顺带修改。
6. m2 使用真实本地浏览器验证修复闭环；无端点配置时 LLM proposer 路径如实返回 None，没有真实模型调用。
