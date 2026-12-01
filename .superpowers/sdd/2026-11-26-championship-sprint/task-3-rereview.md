# Task 3 首轮 P1 修复后独立复审报告

## 结论

- **SPEC_COMPLIANCE=PASS**
- **CODE_QUALITY=APPROVED**
- **P0=0**
- **P1=0**
- **P1-1=CLOSED**

首轮唯一 P1 已关闭。修复只恢复部分 context 中已经显示的最后空行；没有改变 prompt 文本、完整文件 context、validator 判据或隐藏源码边界。本次结论来自直接读取当前源码、独立探针和新鲜测试执行，不采信修复报告的结论。

## 复审范围与完整性

- 工作树：`D:\AI游戏比赛\repo-upload-safety`
- HEAD：`157941ec35d525adea1d2d53ce5e4485492567e2`
- 直接读取：
  - `.superpowers/sdd/2026-11-26-championship-sprint/task-3-review-package.md`
  - `playtest/evidence.py`
  - `tests/m11_evidence.py`
  - `playtest/analyze.py`
- 当前 SHA-256：
  - `playtest/analyze.py`：`f995c86b4c482532e81b79dc8cb09b97201bf9d597322fa21d9c86a6fb74971d`
  - `playtest/evidence.py`：`966fb6e64a7f04b698db654453039c35cf16cda4f87ed818d45639ec4d7d4d3d`
  - `tests/m11_evidence.py`：`d73295f93aeada9733987b84fb7c1fa6c16c8fb59a7114617f709f3df9ea27df`
  - Task 3 before 快照 `playtest/analyze.py`：`873d843c3e4baffbc276ab44f24842017c672de714cd7ac45417990d976f4278`
- 本次只写本报告；未修改源码，未派生子代理，未 commit/push/deploy/publish，未读取凭据。
- 工作树原有其他任务的修改与 untracked 文件均保留，未触碰。

## P1-1 关闭证据

### 1. 精确修复隔离

当前 `playtest/evidence.py:73-77` 的 P1 增量只有：

```python
context[path] = "\n".join(lines[:len(shown)])
if lines[len(shown) - 1] == "":
    context[path] += "\n"
```

独立按行移除这两行后重建修复前字节，得到 SHA-256：

```text
7bd3bf9e318d575678f506bfea46d38eb2c0d432bcd1ae083354c5effc220c2b
```

与首轮评审记录的修复前哈希一致。`numbered_sources`、`_validate_source`、`_validate_behavior`、`validate_evidence` 均位于该分支之后，未包含这两行增量；本次没有改动 validator 判据。

新增回归测试位于 `tests/m11_evidence.py:173-184`，同时断言：

1. prompt `text` 仍精确等于截断前缀；
2. 可见第 2 空行 `excerpt=""` 可验证；
3. context 为 `first\n\n`，`splitlines()` 为 `['first', '']`；
4. 同文件隐藏第 3 行返回 `source_bad_range`；
5. 隐藏文件返回 `source_not_in_context`。

### 2. 指定最小探针

执行：

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe - <<'PY'
# 使用指定 sources、prefix、limit，并调用真实 helper/validator
PY
```

真实输出：

```text
text_repr= '--- game_manager.js ---\n1: first\n2: '
context_repr= {'game_manager.js': 'first\n\n'}
context_splitlines= ['first', '']
visible= EvidenceValidation(valid=True, display='game_manager.js:2-2\n', reason='')
hidden_line= EvidenceValidation(valid=False, display='', reason='source_bad_range')
hidden_file= EvidenceValidation(valid=False, display='', reason='source_not_in_context')
P1-1 probe: PASS
RC=0
```

所有指定断言均通过。

### 3. 回归测试的内存 RED/GREEN

不修改磁盘源码，在单个 Python 进程内：

1. 用 `runpy` 加载新增测试；
2. 将其 helper 替换为删除 P1 两行后的旧逻辑；
3. 确认测试失败；
4. 换回当前真实 helper；
5. 确认同一测试通过。

真实输出：

```text
in_memory_pre_fix_RED= AssertionError EvidenceValidation(valid=False, display='', reason='source_bad_range')
in_memory_current_GREEN= PASS
RC=0
```

这独立证明新增测试能捕获原缺陷，而不是恒真测试。

### 4. 穷举预算与隐藏源码边界

对 **20 组源码夹具 + 1 组多文件夹具**，每组穷举 `limit=0..200`，共 **4221 个预算用例**。覆盖：

- 单个末尾空行、连续三个末尾空行；
- 开头单个/连续空行、只有一个空行、只有两个空行；
- 无最终换行；
- CRLF、单独 CR；
- Unicode LS `\u2028`、PS `\u2029`、NEL `\u0085`；
- VT、FF、FS、GS、RS 及混合行分隔符；
- 空格/Tab 空白行、Unicode 源码内容；
- 完整文件后接部分文件、部分文件后接隐藏文件。

每个用例独立从最终 `text` 解析实际显示行号与内容，并断言：

- `len(text) <= limit`；
- context 的文件集合与实际显示文件集合完全相同；
- `len(context[path].splitlines()) == 实际显示源码行数`；
- context 的 `splitlines()` 逐行等于原源码已显示前缀；
- 每个可见行都能由真实 validator 验证；
- 每个隐藏行都不可验证；
- 每个隐藏文件都返回 `source_not_in_context`；
- 与旧 helper 相比，P1 修复前后 `text` 完全相同；
- 完整文件 context 与旧 helper 及原始输入完全相同。

真实输出：

```text
fixtures=20 multi_file_fixture=1 budgets_per_fixture=201
budget_cases=4221 restored_displayed_blank_cases=215
old_context_blank_line_failures_reproduced=215
budget_and_visibility_probe: PASS
RC=0
```

其中 215 个用例独立复现了旧 context 的末尾空行假阴性；当前实现全部恢复为可见且有效。未发现任何隐藏行或隐藏文件被接受。

### 5. 2048 实码复核

对 `games/2048/original` 调用真实 `source_files`、helper 和 validator，并检查 `_prompt` 中的源码段：

```text
all_files= 13
context_files= 6
numbered_chars= 21969
budget= 22000
partial_files= [('js/local_storage_manager.js', 63, 21)]
hidden_core= ['js/tile.js']
prompt_sources_exact_match= True
visible_lines_valid= True
hidden_line_rejected= source_bad_range
hidden_file_rejected= source_not_in_context
probe: PASS
RC=0
```

`js/local_storage_manager.js` 第 22 行及之后未显示且不可验证；未进入 context 的 7 个文件均不可验证。22000 字符预算未被改变。

## 新鲜命令与真实 RC

以下均从 `D:\AI游戏比赛\repo-upload-safety` 执行。

| 命令 | RC | 实测结果 |
|---|---:|---|
| `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m11_evidence.py` | 0 | 16 个测试全部 PASS，末行 `m11_evidence: PASS` |
| `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m10_analyze.py` | 0 | 38 PASS、4 NOT_RUN（Linux-only），末行 `m10_analyze: PASS` |
| `git diff --check` | 0 | 无输出 |
| `git diff --check -- playtest/analyze.py` | 0 | 无输出 |
| P1-1 指定最小探针 | 0 | PASS |
| 4221 预算/可见性穷举探针 | 0 | PASS |
| 内存 pre-fix RED/current GREEN 探针 | 0 | 旧逻辑失败、当前逻辑通过 |
| 2048 prompt/context/隐藏源码探针 | 0 | PASS |
| P1 精确隔离与 Task 4 边界探针 | 0 | PASS |
| `git status --short && git rev-parse HEAD && sha256sum ...` | 0 | HEAD 与四个哈希符合预期 |

m10 新鲜输出保留两条既有 Gradio 6.0 `Blocks(head=...)` `UserWarning`，来自 `playtest/ui.py:720`，不影响 RC，也未顺手修改。四个未运行项为：

- `test_linux_upload_worker_denies_ip_sockets`
- `test_upload_trial_reaps_chromium_workers`
- `test_linux_upload_worker_subreaper_failure_aborts`
- `test_linux_upload_worker_filter_failure_aborts`

### 补充说明：untracked 文件与空白检查

`playtest/evidence.py` 和 `tests/m11_evidence.py` 当前为 untracked，普通 `git diff --check` 不检查其内容。因此另执行：

```bash
git diff --no-index --check -- /dev/null playtest/evidence.py
git diff --no-index --check -- /dev/null tests/m11_evidence.py
```

两条命令原始 RC 均为 1，因为 `/dev/null` 与新文件存在差异；两者均**无任何空白错误诊断**。再用 Python 断言输出为空且 RC 属于 `{0,1}`，包装探针 RC=0：

```text
playtest/evidence.py: no_whitespace_diagnostics=True raw_no_index_RC=1
tests/m11_evidence.py: no_whitespace_diagnostics=True raw_no_index_RC=1
untracked_whitespace_probe: PASS
RC=0
```

## Spec 逐项核对

| 要求 | 结果 | 独立证据 |
|---|---|---|
| 部分 context 保留已显示末尾空行 | PASS | 指定探针、4221 穷举、215 个旧缺陷用例全部转绿 |
| 不暴露隐藏行 | PASS | 所有夹具、所有预算点、每个隐藏行均被拒绝 |
| 不暴露隐藏文件 | PASS | context 键集合等于实际显示文件集合；隐藏文件均 `source_not_in_context` |
| 不改变 prompt text | PASS | 4221 用例中当前与旧 helper 的 `text` 完全相等 |
| 不改变完整文件 context | PASS | 完整显示时 context 逐字等于输入及旧 helper 输出 |
| 不改变 validator 判据 | PASS | 精确增量只在 helper 部分 context 分支；validator 源码未改；m11 全绿 |
| 精确 excerpt 与空行匹配 | PASS | 可见空行 `excerpt=""` valid；错误 excerpt 测试仍通过 |
| 22000 最终文本预算 | PASS | 2048 为 21969；0..200 穷举无超限 |
| 稳定 reason codes | PASS | m11 覆盖九个 code；隐藏行/文件返回指定 code |
| analyzer 使用编号源码 | PASS | before/current diff 与 m11 integration test；2048 prompt 源码段逐字相同 |
| 无越界 Task 4 接线 | PASS | `analyze.py` 只调用 `numbered_sources(source_files(game_dir))`；无 validator、context helper、evidence 字段、过滤、拒绝计数或渲染接线 |

`analyze.py` 相对 Task 3 before 快照只有三项增量：导入 evidence helper、`_read_sources` 复用 `source_files`、analyzer prompt 使用 `numbered_sources`。HEAD diff 中出现的 `trial_completed` 是既有 Task 1 修改，不属于 Task 3，也未在本次被改动。

## Task 4 边界

当前 `analyze.py` 仍只使用 `numbered_sources`，完全不调用 validator；这是本任务要求的范围。Task 4 未来必须一次调用 `_numbered_sources_with_context()`，将其返回的 `text` 送入模型、将其返回的 `context` 交给 validator。不得另行把完整 `source_files()` 映射交给 validator，否则预算隐藏内容会重新可验证。本任务不负责报告过滤，本次也未发现提前接线。

## 剩余限制

1. m10 的四个 Linux-only 测试在当前 Windows 环境未运行；本报告不宣称 Linux 全量认证。
2. 既有 Gradio 6.0 参数迁移警告仍存在，RC=0；不属于 Task 3 修复范围。
3. 2048 的 `js/tile.js` 未进入 prompt，`js/local_storage_manager.js` 仅显示前 21/63 行；这是既有 22000 预算取舍，不能宣称全部核心源码已覆盖。隐藏内容不可验证已实测。
4. 未运行真实模型批次、完整浏览器试玩、UI 验收或 Task 4 报告接线；这些不属于本次 Task 3 复审范围。
5. validator 是纯函数，只核验调用方传入的 context。Task 4 若绕过同源 helper，安全边界仍由 Task 4 自己的接线正确性保证。
6. 非阻断兼容差异仍存在：旧 `_read_sources` 同优先级排序键为 `p.stem`，新 `source_files` 为完整相对路径；分类优先级未变，现有测试通过，不阻塞 P1-1 关闭。
7. 复审过程中有两个一次性探针脚本因**探针自身**的断言/字符串写法错误返回 RC=1：一个在完整文件也能装入预算时错误断言后续文件必须隐藏；另一个逐字节匹配 P1 字符串时转义不匹配。均未改源码；改为按实际显示集合断言、按行匹配后，最终对应探针 RC=0。产品穷举和最小探针无失败。
8. 普通 `git diff --check` 不覆盖两个 untracked 新文件；已用 `git diff --no-index --check` 补充确认无空白诊断，其原始 RC=1 仅表示与 `/dev/null` 有差异。

## 最终判定

Task 3 满足 brief，首轮 P1-1 已有独立关闭证据，未发现新的 P0/P1。

**SPEC_COMPLIANCE=PASS / CODE_QUALITY=APPROVED / P0=0 / P1=0 / P1-1=CLOSED**
