# Task 4 独立评审：Ground Analyzer Suggestions and Render Verified Evidence

## 裁决

- `SPEC_COMPLIANCE=PASS`
- `CODE_QUALITY=APPROVED`
- `P0=0`
- `P1=0`
- `P2=0`
- 结论：Task 4 的 analyzer grounding、逐条配平、拒绝审计与安全证据渲染符合 brief 和设计规范；未发现需要修改的可复现缺陷。

评审根目录：`D:\AI游戏比赛\repo-upload-safety`。本评审只针对 Task 4，不重做 Task 1/2/3 评审；未修改生产文件，未 commit/push/deploy/publish，未派生子代理，未访问网络或模型端点，未读取凭据。

## 范围与基线核验

- 分支：`fix/upload-safety-1123`；HEAD：`157941ec35d525adea1d2d53ce5e4485492567e2`。
- Task 4 基线为 `task-4-before/playtest/analyze.py` 与 `task-4-before/tests/m10_analyze.py`。
- 当前 `playtest/analyze.py`、`tests/m10_analyze.py` 相对上述快照的 no-index diff 与评审包中的 `task-4-analyze.diff`、`task-4-m10.diff` 逐字一致，两次 `cmp` 均 RC=0。
- 当前四份关键文件 SHA-256 与评审包一致：
  - `playtest/analyze.py`: `38731aade4265af059497ff1ebac82d42149e25896016141a0676e35f3274775`
  - `tests/m10_analyze.py`: `54c43523bd436ca1c6dc7ac983c8e64165b8d846798178aab6a9e048f18abf8e`
  - `playtest/evidence.py`: `966fb6e64a7f04b698db654453039c35cf16cda4f87ed818d45639ec4d7d4d3d`
  - `tests/m11_evidence.py`: `7596325c435cb0f5eedd441384c7b1576e9a8c0591902763c57b7a0d8067d381`
- `tests/m11_evidence.py` 将新测试名反向替换为 `without_report_wiring` 后，SHA-256 为评审包 before 值 `d73295f93aeada9733987b84fb7c1fa6c16c8fb59a7114617f709f3df9ea27df`，证明 Task 4 对该文件只有测试名更新。
- 工作树其他已修改文件属于既有 Task 1/2/3 或安全候选；Task 4 专属增量未越出允许范围。

## 重点核对（file:line 与证据）

### 1. source_text / source_context 同源，helper 仅一次，未显示源码不可核验

- `playtest/analyze.py:83` 只调用一次 `_numbered_sources_with_context(source_files(game_dir))`；`:87` 将返回的 `source_text` 送入 prompt；`:102` 将同一返回的 `source_context` 送入 validator。
- 独立上下文探针记录 `builder_calls=1`，并比对传入 validator 的 context 对象身份与 builder 返回 context 对象身份，结果为同一对象；prompt 包含 builder 返回的完整 `source_text`。
- 探针使用完整源码中真实存在但默认预算未显示的 `js/tile.js:1`：完整映射校验为 valid，analyzer prompt 不含该文件，最终以 `source_not_in_context` 拒绝，配平为 `1/0/1`。
- `playtest/evidence.py:38-79` 只把实际显示文件/行放入 context；`tests/m11_evidence.py:158-184` 覆盖预算截断、未显示后续文件、完整行与末尾空行。本次 m11 全部通过，未回归 Task 3 已关闭的预算/末尾空行 P1。

证据：`task-4-reviewer-context-probe.log/.rc`（RC=0）、`task-4-reviewer-m11.log/.rc`（RC=0）。

### 2. action_trace 完整进入 obs，analyze 不额外推进浏览器

- `playtest/analyze.py:84-86` 构造的 obs 包含 `stats`、`defect`、`render_note` 和 `action_trace`；`:87` 整个 obs 经 JSON 序列化进入 prompt。
- 独立探针确认完整 trace 的 JSON 文本逐字出现在 prompt 中；同时 patch `playtest.agent.run_episode` 与 `playtest.env.shared_browser` 为抛错函数，analyze 仍成功，证明其没有额外推进 episode 或浏览器。
- `tests/m10_analyze.py:119-136` 断言真实 fake trace 进入 prompt；本次通过。

证据：`task-4-reviewer-behavior-probe-2.log/.rc`（RC=0）、`task-4-reviewer-m10.log/.rc`（RC=0）。

### 3. 合法 source 与合法单步/区间 behavior 保留；错误引用拒绝

- 源码核验在 `playtest/evidence.py:94-107`：路径必须来自可见 context，行号必须为 1-based 整数且范围合法，excerpt 必须逐字相等。
- 行为核验在 `playtest/evidence.py:110-140`：步号范围合法、`i` 连续、相邻哈希连续、relation 与 actual changed/unchanged 一致。
- 独立 analyzer 探针结果：
  - 合法 source：`1/1/0`，保留。
  - 合法单步 unchanged behavior：`1/1/0`，保留。
  - 合法 1-3 changed behavior：`1/1/0`，保留，display 为 `steps 1-3 (changed): click -> wait -> ArrowRight; sha256:a -> sha256:c`。
  - 错误行号：`source_excerpt_mismatch`，拒绝。
  - 越界行号：`source_bad_range`，拒绝。
  - 错误 excerpt：`source_excerpt_mismatch`，拒绝。
  - 未知路径：`source_not_in_context`，拒绝。
  - 无 trace：`behavior_trace_unavailable`，拒绝。
  - 非法步号：`behavior_bad_range`，拒绝。
  - 断裂轨迹：`behavior_discontinuous`，拒绝。
  - 矛盾 relation：`behavior_relation_mismatch`，拒绝。
- `tests/m11_evidence.py:46-136` 覆盖相同正负对照，本次 16 项全部通过。

证据：`task-4-reviewer-behavior-probe-2.log/.rc`（RC=0）、`task-4-reviewer-m11.log/.rc`（RC=0）。

### 4. 非 dict、旧自由 code_ref、缺失 evidence 均拒绝

- `playtest/analyze.py:100-105` 对每个原始条目取 evidence；非 dict 条目转为 `None` 后进入同一 validator，并记录拒绝原因。
- `tests/m10_analyze.py:108-116` 覆盖旧自由 `code_ref` 与非 dict suggestion。
- 独立探针确认旧 `code_ref`、非 dict 字符串、缺失 evidence 均以 `missing_evidence` 拒绝，且 `submitted=1, accepted=0, rejected=1`。

### 5. submitted / accepted / rejected 配平，拒绝审计安全且被拒正文不进入报告

- `playtest/analyze.py:95-113` 以原始 list 长度计算 submitted，每个条目只进入 accepted 或 rejected；`:104` 审计行只有 `{"index": i, "reason": result.reason}`。
- 独立混合探针为 `submitted=3, accepted=1, rejected=2`；所有审计行键集合严格为 `{index, reason}`。
- `tests/m10_analyze.py:139-167` 覆盖 6 条混合建议、精确 reason code、审计行键集合及被拒文本不渲染。
- 独立探针在被拒 problem/suggestion 中使用唯一标记，确认标记不出现在报告；非 dict 被拒文本同样不出现。

### 6. dataclass 新字段保持 positional 参数兼容

- `playtest/analyze.py:22-30`：`Suggestion` 原五字段顺序不变，末尾追加 `evidence`、`evidence_text`，均有默认值。
- `playtest/analyze.py:33-43`：`AnalysisReport` 原七字段顺序不变，末尾追加 `rejected_suggestions`、`evidence_counts`，均有默认工厂。
- AST 对比 before/current 字段序列，并通过旧五参数 `Suggestion(...)`、旧七参数 `AnalysisReport(...)` 构造；`tests/m10_analyze.py:82-87` 本次通过。

证据：`task-4-reviewer-scope-compat.log/.rc`（RC=0）。

### 7. 报告披露核验依据、拒绝总数、建议标签与诚实负

- `playtest/analyze.py:130` 保留“AI 建议·供参考”。
- `:136-144` 对 accepted 建议显示“依据已核验”和 `evidence_text`。
- `:147-150` 显示拒绝总数及“不会作为事实展示”。
- `:128` 保留“未发现崩溃/报错”的诚实负限定；`:145-146` 在无 accepted 时显示“本次未产出具体建议”。
- 本次 m10 的标签、诚实负、混合拒绝披露测试全部通过；独立渲染探针再次确认这些披露存在。

### 8. 不可信源码 HTML 以缩进代码块输出

- `playtest/analyze.py:142-143` 对 evidence 的每一行加四空格缩进，空行保持为空行，不把源码 HTML 作为可执行 Markdown。
- `tests/m10_analyze.py:170-182` 覆盖 `<img src=x onerror=...>`。
- 独立渲染探针确认包含 `<img ...>` 的报告行严格为 `    <img ...>`，没有未缩进副本。

### 9. Task 4 范围与 m11 限制

- Task 4 的 analyzer/m10 增量与 before 快照 diff 精确匹配评审包，未改动 `playtest/evidence.py` 的 validator 判据。
- m11 仅测试名变化，反向替换后哈希匹配 before。
- 未发现 Task 4 越界修改其他模块。

## 发现

无 P0 / P1 / P2 可复现缺陷。故无单独的最小复现、影响与修复建议条目。

## 本次命令与真实 RC

以下命令均在 `D:\AI游戏比赛\repo-upload-safety` 执行；Python 命令使用 `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe`。RC 来自各命令保存的 `.rc` 文件，不取自实施者报告。

| 命令 | 真实 RC | 本次结果 | 日志 / RC |
|---|---:|---|---|
| `tests/m11_evidence.py` | 0 | 16 PASS | `task-4-reviewer-m11.log/.rc` |
| `tests/m10_analyze.py` | 0 | 46 PASS；4 Linux-only NOT_RUN | `task-4-reviewer-m10.log/.rc` |
| `tests/m0_smoke.py` | 0 | 38 PASS checks | `task-4-reviewer-m0.log/.rc` |
| `tests/m2_fix.py` | 0 | 33 PASS checks | `task-4-reviewer-m2.log/.rc` |
| `git diff --check` | 0 | 日志为空，无 whitespace error | `task-4-reviewer-diff-check.log/.rc` |

m11 与 m10 在附加探针完成后又各重跑一次，最终 RC 仍为 0；`git diff --check` 也再次 RC=0。m10 日志中的两条 Gradio 6 `Blocks(head=...)` UserWarning 来自未改动的 `playtest/ui.py`，不是失败。

附加独立探针：

| 探针 | 真实 RC | 结果 |
|---|---:|---|
| 隐藏真实源码 / helper 调用次数 / context 身份 | 0 | 全部符合预期 |
| analyzer 正负矩阵、完整 trace、无浏览器推进 | 0 | 15 个场景符合预期 |
| 哈希、字段顺序、positional 兼容、HTML 缩进 | 0 | 全部符合预期 |
| before 快照内存 RED 行为探针 | 0 | 旧代码丢弃结构化 source、无 evidence_counts、prompt 无 action_trace |
| analyzer diff 与评审包 `cmp` | 0 | 逐字一致 |
| m10 diff 与评审包 `cmp` | 0 | 逐字一致 |

如实保留一次评审探针自身的失败：`task-4-reviewer-behavior-probe.log/.rc` RC=1，原因是探针把同一标记同时用于 accepted 建议并断言该标记不存在，属于评审夹具错误，不是产品失败；修正标记后的 `task-4-reviewer-behavior-probe-2.log/.rc` RC=0。

## RED / GREEN 证据核对

- 实施者历史 `task-4-red-m10.log/.rc` 为 RC=1，首个失败是合法结构化 source 未被保留；历史 `task-4-red-m11.log/.rc` 为 RC=0，作为 Task 3 validator 基线控制项。
- 本次没有修改生产文件来重演历史时序，而是从 `task-4-before/playtest/analyze.py` 内存加载旧模块，独立确认：结构化 source 被丢弃、旧 report 无 `evidence_counts`、旧 prompt 不含 `action_trace`。探针 RC=0。
- 当前 GREEN 以本次 fresh m11/m10/m0/m2 与 diff check 的 RC=0 为准。

## 未验证项（not_verified）

1. `not_verified`：真实模型端点是否稳定遵循新 evidence prompt；按约束未访问网络或模型端点，本次使用 FakeClient。
2. `not_verified`：Gradio 浏览器中报告证据代码块的像素级视觉、移动端布局；本次验证到 Markdown 文本层与既有 m10 UI 回归，未做 Task 4 专项截屏验收。
3. `not_verified`：m10 的 4 个 Linux-only 安全测试；Windows 下按既有规则 NOT_RUN。它们不是 Task 4 grounding 逻辑的替代验证。
4. `not_verified`：实施者“先 RED、后实现、再 GREEN”的严格墙钟顺序；历史 RC/日志已核对，旧模块行为已独立复现，但未改生产文件重演时间顺序。
5. `not_verified`：Task 1/2/3 的完整正确性；按评审边界未重做，只验证指定回归与 Task 4 专属增量。
6. 边界说明：模型 `summary` 仍是自由文本，brief 的 grounding 约束针对 suggestions；accepted 只证明引用事实存在，不证明建议主观正确。此项不作为 Task 4 缺陷。
