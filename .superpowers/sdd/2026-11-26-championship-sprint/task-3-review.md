# Task 3 独立评审报告

## 结论

- **SPEC_COMPLIANCE=FAIL**
- **CODE_QUALITY=CHANGES_REQUIRED**
- **P0=0**
- **P1=1**

Task 3 的主体接口、behavior validator、analyzer 编号接线和隐藏源码拒绝机制均符合要求；但部分文件的行前缀 context 在“截断点恰好落在空行”时丢失该空行，导致 prompt 中确实显示的有效源码行无法通过 validator。该缺陷违反空行精确匹配及 prompt/context 同源要求，需修复并补回归测试后再验收。

本评审只读源码与测试，未修改任何源码，未派生子代理，未 commit/push/deploy/publish，未读取凭据。唯一写入文件为本报告。

## P1 发现

### P1-1：部分文件 context 丢失截断点处的末尾空行

**位置：**

- `D:\AI游戏比赛\repo-upload-safety\playtest\evidence.py:65-75`
- `D:\AI游戏比赛\repo-upload-safety\playtest\evidence.py:98`
- 测试缺口：`D:\AI游戏比赛\repo-upload-safety\tests\m11_evidence.py:158-170`

**要求依据：**

- Brief 要求带行号文本与真正进入 prompt 的源码集合同源，部分文件只能暴露已显示行。
- Brief 要求 excerpt 与 `"\n".join(lines[start - 1:end])` 精确比较，空行和空格必须参与比较。

**根因：**

`_numbered_sources_with_context()` 对部分显示文件执行：

```python
context[path] = "\n".join(lines[:len(shown)])
```

当 `shown` 的最后一行是空字符串时，这个 join 结果以单个 `\n` 结尾；validator 随后调用 `splitlines()`，会丢弃这个末尾空行。于是 prompt 文本仍正确包含 `2: `，但 context 只重新解析出第 1 行。

**最小复现（内存，不改真实文件）：**

```python
from playtest.evidence import _numbered_sources_with_context, validate_evidence

sources = {"game_manager.js": "first\n\nsecret\n"}
prefix = "--- game_manager.js ---\n1: first\n2: "
text, context = _numbered_sources_with_context(sources, limit=len(prefix))
ref = {"type": "source", "path": "game_manager.js",
       "line_start": 2, "line_end": 2, "excerpt": ""}
result = validate_evidence(ref, context, [])
```

实测输出：

```text
text_repr= '--- game_manager.js ---\n1: first\n2: '
context_repr= 'first\n'
context_splitlines= ['first']
displayed_blank_line= True
partial_result= EvidenceValidation(valid=False, display='', reason='source_bad_range')
full_result= EvidenceValidation(valid=True, display='game_manager.js:2-2\n', reason='')
DEFECT_CONFIRMED: displayed blank line missing from partial context
```

**影响：**

- 模型可以真实看到第 2 空行，却无法提交可验证的 source evidence，产生假阴性。
- prompt 与 context 不再逐行同源，违反 Task 3 的精确接口语义。
- 未发现隐藏源码因此被接受：该问题是“可见行无法验证”，不是“不可见行可验证”，故定为 P1 而非 P0。

**修复要求（本评审未实施）：**

1. 部分 context 必须保留已显示行的完整数量，包括截断点处的末尾空行；不能只保留 `splitlines()` 后可见的非末尾空行。
2. 在 `tests/m11_evidence.py` 增加“预算恰好截断在空行后”的正例，并同时断言隐藏的下一行仍被拒绝。
3. 修复后重跑 m11、m10、2048 实测和本报告中的隐藏源码负向探针。

## 逐项核对

| 核对项 | 结果 | 独立证据 |
|---|---|---|
| Task 3 diff 与基线 | PASS | HEAD 为 `157941ec35d525adea1d2d53ce5e4485492567e2`；当前三个 Task 3 文件 SHA-256 与评审包完全一致；`task-3-before/playtest/analyze.py` 哈希也一致。 |
| analyzer 增量边界 | PASS | before/current diff 只有新增 evidence import、`_read_sources` 改用 `source_files`、prompt 改用 `numbered_sources(source_files(...))`。`trial_completed`、报告 dataclass、建议过滤和渲染均未改动；没有 Task 4 的 `evidence`、`evidence_text`、`rejected_suggestions`、`evidence_counts` 接线。 |
| RED 原因 | PASS | 归档 `task-3-red.log` 明确为 `ModuleNotFoundError: No module named 'playtest.evidence'`，`task-3-red.rc=1`；内存 import blocker 重放同一异常并 RC=0（探针自身成功）。 |
| 测试非恒真 | PASS | 5 个内存变异全部被现有测试捕获：always-valid、忽略 excerpt、忽略 hash 连续性、全量 context 泄漏、analyzer 未编号。 |
| source 路径成员关系 | PASS | `evidence.py:92-96` 要求字符串、存在于传入 sources、非 `/` 绝对路径、无反斜杠、无 `..` 路径段；`../game.js`、缺失路径、绝对路径、反斜杠路径、非字符串均有负例。 |
| source 1-based inclusive 范围 | PASS | `evidence.py:97-101` 使用 `1 <= start <= end <= len(lines)`，切片 `start - 1:end`；0、99、逆序、缺字段均拒绝。 |
| source bool/浮点拒绝 | PASS | `_integer()` 明确排除 bool；m11 覆盖 `True`、`False`、`1.0`、字符串和 None。 |
| source excerpt 精确匹配 | 部分 FAIL | 普通单行、多行、空格、完整 context 中空行均逐字匹配；伪称换行、空/None excerpt（非空源码行）拒绝。部分 context 截断在末尾空行时触发 P1-1。 |
| behavior 空 trace / 范围 / bool | PASS | 非 list 或空 list 返回 `behavior_trace_unavailable`；1-based 范围与 `_integer()` 拒绝 0、4、逆序、bool、float、字符串、None。 |
| behavior i 连续 | PASS | `evidence.py:121-130` 要求所选行 `i == start - 1 + offset`，并拒绝 bool/非整数/非 dict。 |
| behavior 相邻 hash 连续 | PASS | 第二行起 `hash_before` 必须等于前一行 `hash_after`；hash 必须为字符串；broken hash 负例通过。 |
| unchanged / changed 语义 | PASS | unchanged 要求所有行 before==after；changed 只要求至少一行不同。独立探针验证“变化后回到同一 hash”的 changed 有效，以及“首尾相同但中间变化”的 unchanged 拒绝。 |
| 稳定 reason codes | PASS | 9 个规定 code 均有精确断言；独立矩阵逐一返回预期 code，invalid 的 display 均为空。 |
| 22000 最终文本预算 | PASS | 预算按最终带行号文本 `len(text)` 计算，包含文件头、行号和分隔符；2048 实测 21969 ≤ 22000。 |
| 完整行前缀 | PASS | 文本构造一次加入整行，不截半行；穷举 0..179 的 180 个预算点均满足 `len(text) <= limit` 且显示行逐字等于原文件前缀。 |
| 部分文件只暴露已显示行 | 部分 FAIL | 不暴露隐藏行，也不会在部分截断后加入后续文件；但 P1-1 导致截断点为空行时 context 少一个已显示空行。 |
| 未显示文件/行不可验证 | PASS | 2048 隐藏 storage 第 22 行返回 `source_bad_range`，隐藏 `js/tile.js` 返回 `source_not_in_context`；穷举预算探针隐藏源码接受数为 0。 |
| sources 与 prompt 同源 | 部分 FAIL | `_numbered_sources_with_context()` 在同一循环生成 text/context；实际 2048 analyzer user prompt 的源码段与 `numbered_sources(source_files(...))` 逐字相同，文件头集合与 context 键集合相同。但 P1-1 使部分文件内容不逐行同源。 |
| 不存在另行全量映射绕过 | PASS（Task 3 范围） | 当前 analyzer 不调用 validator，也没有把完整 `source_files()` 映射交给 validator；`numbered_sources()` 只返回同源 helper 的 text。Task 4 未来必须使用 helper 返回的 context，不能另行传完整映射。 |
| `source_files` 优先级与键形状 | PASS | 只读 `.html/.js/.css`；键为 POSIX 正斜杠相对路径；优先级为核心 JS、其他 JS、HTML/CSS、polyfill JS，同优先级按完整相对路径稳定排序。 |
| 异常返回路径 | 不适用 | 本任务未要求文件读取异常映射为 reason code；实现没有 try/except 吞异常，文件系统异常会直接传播。 |
| analyzer 是否越界实现 Task 4 | PASS | 仅接线带行号源码 prompt；未实现报告 evidence 字段、过滤、拒绝计数或渲染。 |

**非阻断差异：** 旧 `_read_sources` 同优先级排序键是 `p.stem`，新 `source_files` 是完整相对路径。优先级分类未变，现有 m10 与 2048 测试不受影响，但严格说这不是完全位级兼容；可在后续清理时统一，不应阻塞 P1 修复。

## 2048 实测

对 `D:\AI游戏比赛\repo-upload-safety\games\2048\original` 调用 `source_files()` 与 `_numbered_sources_with_context()`，并用 FakeClient 捕获 `analyze_game()` 真正发送的 user prompt：

```text
all_files= 13
context_files= 6
numbered_chars= 21969
budget= 22000
partial_files= [('js/local_storage_manager.js', 63, 21)]
hidden_core= ['js/tile.js']
context_paths= ['js/application.js', 'js/game_manager.js', 'js/grid.js',
                'js/html_actuator.js', 'js/keyboard_input_manager.js',
                'js/local_storage_manager.js']
prompt_sources_exact_match=True
visible_line_valid=True
hidden_line_rejected= source_bad_range
hidden_file_rejected= source_not_in_context
probe: PASS
RC=0
```

未进入 context 的 7 个文件是：

- `js/tile.js`（核心文件，未覆盖）
- `index.html`
- `style/fonts/clear-sans.css`
- `style/main.css`
- `js/animframe_polyfill.js`
- `js/bind_polyfill.js`
- `js/classlist_polyfill.js`

因此不能声称 2048 的全部源码或全部核心源码已进入模型；`js/local_storage_manager.js` 也只显示前 21/63 行。隐藏内容不可验证这一点已由负向探针证明。

## 新鲜执行与真实 RC

以下命令均从 `D:\AI游戏比赛\repo-upload-safety` 执行。

### 1. Task 3 测试

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m11_evidence.py
```

- **RC=0**
- 15 个顶层测试全部 `PASS`
- 末行：`m11_evidence: PASS`

### 2. Analyzer 回归

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m10_analyze.py
```

- **RC=0**
- **38 PASS，4 NOT_RUN（Linux-only）**
- 末行：`m10_analyze: PASS`
- 两条既有 Gradio 6.0 `Blocks(head=...)` UserWarning，不影响 RC。

### 3. diff 空白检查

```bash
git diff --check
```

- **RC=0**
- 无输出。

### 4. 哈希与漂移复核

```bash
sha256sum playtest/analyze.py playtest/evidence.py tests/m11_evidence.py \
  .superpowers/sdd/2026-11-26-championship-sprint/task-3-before/playtest/analyze.py
```

- **RC=0**
- 评审前后哈希一致：

```text
f995c86b4c482532e81b79dc8cb09b97201bf9d597322fa21d9c86a6fb74971d  playtest/analyze.py
7bd3bf9e318d575678f506bfea46d38eb2c0d432bcd1ae083354c5effc220c2b  playtest/evidence.py
3fe1ed761702c79ccc2cdf51b132abf001b7c5ca802cf56b5a6817f2564f29f7  tests/m11_evidence.py
873d843c3e4baffbc276ab44f24842017c672de714cd7ac45417990d976f4278  task-3-before/playtest/analyze.py
```

### 5. 独立内存探针

均使用：

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe - <<'PY'
...
PY
```

| 探针 | RC | 结果 |
|---|---:|---|
| 缺失 `playtest.evidence` 的 import blocker 重放 | 0 | 捕获预期 `ModuleNotFoundError`，探针自身 PASS；历史真实 RED 仍以归档 RC=1 为准。 |
| 5 个测试变异 | 0 | 5/5 变异被测试捕获，`mutation_probe: PASS`。 |
| 2048 prompt/context 与隐藏源码负向探针 | 0 | prompt 源码段逐字相同；可见行有效；隐藏行/文件分别返回 `source_bad_range` / `source_not_in_context`。 |
| P1-1 末尾空行最小复现 | 0 | 确认 prompt 显示 `2: `，但部分 context 对该行返回 `source_bad_range`。 |
| 0..179 预算穷举 | 0 | 180 个预算点均无隐藏源码接受；14 个点出现同一末尾空行 context 缺陷，失败预算为 36..49。 |
| behavior 角点 | 0 | changed 可“变化后回到同 hash”；unchanged 拒绝中间变化；完整 context 空行 excerpt 可精确验证。 |
| 9 个 reason code 矩阵 | 0 | 9/9 返回预期稳定 code，invalid display 均为空。 |

## 已知限制

1. **P1-1 尚未修复**：当前 m11/m10 全绿不代表覆盖了“部分文件截断在末尾空行”的场景。
2. m10 的 4 个 Linux-only 测试在 Windows 上未运行；本报告不宣称 Linux 全量认证。
3. 未运行真实模型批次、UI 验收或 Task 4 报告接线；这些不属于 Task 3 范围。
4. 归档包只保留了初始缺失模块 RED；实施报告所述“analyzer 尚未编号”的中间 RED 没有独立日志。本次用“未编号 analyzer prompt”内存变异证明现有 integration test 能捕获该缺陷。
5. validator 是纯函数，只信任调用方传入的 `sources`。若未来 Task 4 误传另行读取的完整映射，隐藏源码会再次可验证；Task 3 当前没有这种生产接线，但 Task 4 必须复用 `_numbered_sources_with_context()` 的 context。
6. 2048 的 `js/tile.js` 未进入 prompt，`js/local_storage_manager.js` 仅部分显示；不得把未显示源码称为已覆盖。

## 最终判定

Task 3 可在修复 **P1-1** 并增加对应回归测试后重新提交评审。当前结果保持 **SPEC_COMPLIANCE=FAIL / CODE_QUALITY=CHANGES_REQUIRED / P0=0 / P1=1**。
