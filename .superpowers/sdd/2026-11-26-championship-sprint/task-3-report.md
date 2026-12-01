# Task 3 实施报告：结构化 Evidence Validator

## 结论

**DONE_WITH_CONCERNS**

- 分支：`fix/upload-safety-1123`
- BASE：`157941ec35d525adea1d2d53ce5e4485492567e2`
- 工作目录：`D:\AI游戏比赛\repo-upload-safety`
- 已按严格 TDD 先创建 `tests/m11_evidence.py`，确认因 `playtest.evidence` 不存在而 RED，再实现 validator。
- m11 GREEN RC=0；m10 回归 RC=0。
- 未接入 Task 4 的报告字段、建议过滤、拒绝计数或 `evidence_text` 渲染；本任务只把 analyzer 的源码 prompt 改为带行号视图。
- 未 commit / push / deploy / publish；未读取或落盘凭据；未修改 `probe/`、detector 阈值、游戏夹具或 replay/fix 语义。
- Task 1 未提交安全候选保留原状；对照接手快照，`playtest/analyze.py` 的增量只有本任务的源码上下文改动。

## 修改文件

### 实现

- `D:\AI游戏比赛\repo-upload-safety\playtest\evidence.py`（新增）
  - `source_files(game_dir)`：只读取 `.html` / `.js` / `.css`，键为 POSIX 正斜杠相对路径。
  - `numbered_sources(sources, limit=22000)`：生成 `--- path ---` 文件头和 `N: content` 行号文本。
  - `_numbered_sources_with_context(sources, limit=22000)`：单次选择同时返回 prompt 文本和实际显示的 sources 子集，供 Task 4 同源接入。
  - `EvidenceValidation(valid, display, reason)`。
  - `validate_evidence(ref, sources, action_trace)`：源码与行为证据核验，全部失败返回稳定 reason code，不吞异常。
- `D:\AI游戏比赛\repo-upload-safety\playtest\analyze.py`（修改）
  - 从 `.evidence` 引入 `numbered_sources` / `source_files`。
  - `_read_sources` 保留未编号原文视图，继续兼容既有测试和调用方。
  - `analyze_game()` 的 prompt 改用 `numbered_sources(source_files(game_dir))`；报告行为未接线。

### 测试与证据

- `D:\AI游戏比赛\repo-upload-safety\tests\m11_evidence.py`（新增）
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-3-red.log`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-3-red.rc`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-3-green-m11.log`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-3-green-m11.rc`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-3-green-m10.log`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-3-green-m10.rc`
- 本报告。

## RED / GREEN 实测

以下命令均从 `D:\AI游戏比赛\repo-upload-safety` 执行。

### 1. 初始 RED：测试先于实现

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m11_evidence.py
```

真实 RC：**1**

保存日志：`task-3-red.log`；保存 RC：`task-3-red.rc`（内容为 `1`）。

关键输出：

```text
File "D:\AI游戏比赛\repo-upload-safety\tests\m11_evidence.py", line 8, in <module>
    from playtest.evidence import (
...
ModuleNotFoundError: No module named 'playtest.evidence'
```

失败原因正是缺失实现，不是测试语法或夹具错误。

### 2. 中间 RED：analyzer 尚未使用带行号上下文

实现 `playtest/evidence.py` 后、修改 `analyze.py` 前，复跑同一命令：

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m11_evidence.py
```

真实 RC：**1**。前 14 个测试通过，最后一个测试在以下断言失败：

```text
assert "--- game.js ---\n1: const state = {};" in prompt
AssertionError
```

这证明测试确实覆盖 analyzer prompt 的编号接线，而不是仅验证新模块存在。

### 3. m11 GREEN

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m11_evidence.py
```

真实 RC：**0**

保存日志：`task-3-green-m11.log`；保存 RC：`task-3-green-m11.rc`（内容为 `0`）。

实测输出：**15 个顶层测试全部 PASS**，末行：

```text
m11_evidence: PASS
```

### 4. m10 GREEN

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m10_analyze.py
```

真实 RC：**0**

保存日志：`task-3-green-m10.log`；保存 RC：`task-3-green-m10.rc`（内容为 `0`）。

实测输出：**38 PASS，4 NOT_RUN（Linux-only）**，末行：

```text
m10_analyze: PASS
```

两条 Gradio 6.0 `UserWarning` 来自既有 `playtest/ui.py` 的 `Blocks(head=...)` 参数，不影响退出码，本任务未顺手修改。

## 上下文预算与 sources 同源实现

### 文件优先级

`source_files()` 复用原 `_read_sources` 的核心优先级：

1. 核心 JS（`game_manager` / `grid` / `tile` / `html_actuator` / `keyboard_input_manager` / `local_storage_manager` / `application`）；
2. 其他 JS；
3. HTML / CSS；
4. polyfill JS。

同一优先级内按完整相对路径稳定排序。只读取 HTML / JS / CSS；例如 `js/game_manager.js` 不会变成 Windows 反斜杠键。

### 一次选择，文本与映射同源

`_numbered_sources_with_context()` 在同一个循环里构造两种产物：

- `text`：真正送入 prompt 的带行号文本；
- `context`：`text` 中实际显示的源码映射。

选择规则：

- 空源码块跳过；
- 完整文件块放得下时，整块纳入；
- 当前文件块放不下时，只纳入预算内**完整行前缀**，不截半行；
- 发生行前缀截断后停止，不继续塞入低优先级文件；
- 部分显示的文件在 `context` 中只保留已显示行；未显示文件不进入 `context`；
- 文件头后没有任何完整源码行时，连文件头也不保留；
- 22000 字符预算按最终带行号文本计算，分隔符也计入。

因此 Task 4 应一次调用该内部函数，把返回的 `text` 送入模型、把返回的 `context` 交给 validator；**不能**把另行读取的完整 `source_files()` 映射交给 validator，否则被预算隐藏的文件或行会被错误接受。

当前 `numbered_sources()` 是上述函数的纯文本封装；`analyze_game()` 已使用该文本。`_read_sources()` 保留旧原文视图仅供兼容，不是 validator 的上下文来源。

### 2048 实测量

对 `games/2048/original` 调用 `source_files()` + `_numbered_sources_with_context()`，实测：

```text
all_files=13
context_files=6
numbered_chars=21969
budget=22000
partial_files=[('js/local_storage_manager.js', 63, 21)]
missing_core=['tile']
```

即带行号开销后，2048 的 `js/local_storage_manager.js` 只显示前 21/63 行，`js/tile.js` 未进入 prompt。validator 会拒绝未显示的 storage 行和 tile 引用。此预算取舍见 Concerns；实现没有靠提高预算或把隐藏源码混入 context 来“凑绿”。

## Validator 判定

### 源码证据

- 缺对象、空对象或缺 `type`：`missing_evidence`。
- 非 `source` / `behavior` 类型，或非法 behavior relation：`unknown_type`。
- path 必须是非绝对、正斜杠、无 `..` 的字符串，且实际存在于传入 context；否则 `source_not_in_context`。
- `line_start` / `line_end` 必须是整数且非 bool；范围满足 `1 <= start <= end <= len(lines)`；否则 `source_bad_range`。
- excerpt 必须逐字等于 `"\n".join(lines[start - 1:end])`；空行、行首尾空格均参与比较；否则 `source_excerpt_mismatch`。
- display 包含 path、1-based inclusive 范围和 excerpt。

### 行为证据

- trace 必须是非空 list；否则 `behavior_trace_unavailable`。
- step 是整数且非 bool，满足 `1 <= start <= end <= len(trace)`；否则 `behavior_bad_range`。
- 范围内 row 必须是 dict，`i` 必须是从 `start - 1` 开始的连续整数，`hash_before` / `hash_after` 必须是字符串；否则 `behavior_discontinuous`。
- 后一行 `hash_before` 必须等于前一行 `hash_after`；否则 `behavior_discontinuous`。
- `unchanged` 要求每一步 before == after；`changed` 要求至少一步不同；否则 `behavior_relation_mismatch`。
- display 包含范围、relation、actions 和首尾 boundary hashes。
- 只核验真实 trace 的引用与哈希关系，不判断建议主观正确性。

## 测试矩阵

| 测试 | 覆盖 | 预期 |
|---|---|---|
| `test_source_exact_single_line_and_multiline_ranges` | 单行、多行、空行、行首尾空格、行尾换行 | 正例 valid；伪称换行 mismatch |
| `test_source_rejects_wrong_or_empty_excerpt` | 错源码、空 excerpt、None | `source_excerpt_mismatch` |
| `test_source_rejects_paths_outside_model_context` | `../game.js`、缺失、绝对路径、反斜杠、非字符串 | `source_not_in_context` |
| `test_source_rejects_bad_ranges_and_non_integer_bounds` | 0、99、逆序、bool、float、字符串、None、缺字段 | `source_bad_range` |
| `test_missing_and_unknown_evidence_types` | 空/缺 type、未知 type、缺/非法 relation | `missing_evidence` / `unknown_type` |
| `test_behavior_accepts_single_step_and_changed_interval` | 单步 unchanged、区间 changed、display 内容 | valid |
| `test_behavior_rejects_relation_mismatch` | 区间 unchanged 矛盾、单步 changed 矛盾 | `behavior_relation_mismatch` |
| `test_behavior_rejects_bad_ranges_and_non_integer_steps` | step 0、4、逆序、bool、float、字符串、None | `behavior_bad_range` |
| `test_behavior_requires_nonempty_trace_list` | None、空 list、tuple、dict、字符串 | `behavior_trace_unavailable` |
| `test_behavior_rejects_broken_hashes_and_step_indices` | 第二行 broken hash、i 断裂/bool、hash 非字符串、row 非 dict | `behavior_discontinuous` |
| `test_numbered_sources_uses_core_priority_and_exact_line_numbers` | 精确编号文本、核心/普通 JS/HTML/CSS/polyfill 优先级 | 文本与顺序精确匹配 |
| `test_budget_only_exposes_displayed_files_and_complete_lines` | 预算只放一行、隐藏行/文件、仅有文件头 | 可见行 valid；隐藏行/文件拒绝 |
| `test_budget_keeps_whole_later_blocks_when_they_fit` | 完整块纳入 | context 与输入一致 |
| `test_source_files_reads_only_supported_files_with_forward_slash_keys` | 扩展名过滤、正斜杠键、优先级 | 只返回 HTML/JS/CSS |
| `test_analyze_prompt_receives_numbered_sources_without_report_wiring` | analyzer 实际 prompt | 带行号源码出现；报告不接线 |

九个稳定 reason code 均有断言覆盖；每个无效结果同时断言 `valid == False`、reason 精确且非空、display 为空。

## Concerns / 已知限制

1. **2048 核心 `tile.js` 受带行号预算挤压**：核心 JS 完整编号文本超过 22000；当前按既有优先级保留核心前缀，导致 `local_storage_manager.js` 部分显示、`tile.js` 未显示。安全上已由同源 context 保证隐藏内容不可验证；分析覆盖面这一取舍需在 Task 4 验收时知悉，不能宣称所有核心源码都进入模型。
2. **报告 grounding 尚未接线**：本任务按要求未实现 `Suggestion.evidence` / `evidence_text`、`AnalysisReport.rejected_suggestions` / `evidence_counts` 或报告披露。Task 4 必须复用 `_numbered_sources_with_context()`，不能绕过预算映射。
3. **平台覆盖限制**：m10 在 Windows 实测 38 PASS、4 个 Linux-only NOT_RUN；没有把本任务描述成目标 Linux 全量认证。
4. **既有警告**：m10 输出两条 Gradio 6.0 参数迁移 `UserWarning`，RC 仍为 0；与本任务无关，未扩大修改范围。
5. **验证范围**：按要求验证 m11 与 m10；未运行真实模型批次、`tools/certify.py fast/full` 或 UI 截图验收。
