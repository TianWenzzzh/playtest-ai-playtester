# Task 4 Brief: Ground Analyzer Suggestions and Render Verified Evidence

## 绑定约束
- 工作树：`D:\AI游戏比赛epo-upload-safety`，分支 `fix/upload-safety-1123`。
- 保留 Task 1/2/3 的全部未提交候选；不得还原、格式化或修改无关文件。
- 不 commit/push/deploy/publish/正式提交；不派生子代理；不读取或输出凭据。
- Python 命令使用 `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe`。
- 严格 TDD：先改测试并保存真实 RED RC/日志，再最小实现，随后保存 GREEN RC/日志。
- validator 只核验引用事实，不判断建议主观正确性；被拒建议正文不得出现其 problem/suggestion 文本。
- 模型输出与上传源码均不可信；报告渲染不得把证据文本当 HTML 执行。

## 主控裁决
- `Suggestion.evidence` / `evidence_text` 与 `AnalysisReport.rejected_suggestions` / `evidence_counts` 作为带默认值字段追加到 dataclass 末尾，保留既有 positional 参数顺序。
- `analyze_game()` 必须一次调用 `_numbered_sources_with_context()`；同一个返回的 `text` 进入 prompt，同一个返回的 `context` 进入 validator。禁止把完整 `source_files()` 映射用于核验。
- `submitted` 是模型 suggestions 列表的原始条目数；每个条目都须得到 accepted 或 rejected，非 dict 条目以 `missing_evidence` 拒绝，三者必须配平。
- `code_ref` 不再是模型输入字段，只从 `EvidenceValidation.display` 派生；仅提供旧自由文本 `code_ref` 的建议必须拒绝。
- 行为轨迹来自 `episode.action_trace`，无轨迹时行为证据拒绝；不得为了产生行为建议额外推进浏览器。
- 证据在 Markdown 中以缩进代码块渲染，避免上传源码中的 HTML 被当作可执行标记；保留“依据已核验”和拒绝数量披露。
- Task 4 只改 `playtest/analyze.py`、`tests/m10_analyze.py`（如需可改 m11 中已过时的测试名，但不得改 validator 判据）及本任务证据文件。

## 实施前快照
- `task-4-before/playtest/analyze.py`
- `task-4-before/tests/m10_analyze.py`
- 任务专属 diff 必须相对这两份快照，不能把 Task 1/2/3 的变更算入 Task 4。

---

### Task 4:Ground Analyzer Suggestions and Render Verified Evidence

**Files:**
- Modify: `playtest/analyze.py:20-134`
- Modify: `tests/m10_analyze.py:30-45`
- Test: `tests/m11_evidence.py`

**Interfaces:**
- `Suggestion.evidence: dict[str, Any]`
- `Suggestion.evidence_text: str`
- `AnalysisReport.rejected_suggestions: list[dict[str, Any]]`
- `AnalysisReport.evidence_counts: dict[str, int]` with `submitted / accepted / rejected`.
- Existing `code_ref` remains a display string derived from validated evidence.

- [ ] **Step 1: Upgrade the valid fixture and add integration negatives**

Replace the old `js/game_manager.js:move` fixture with a real exact line from the current 2048 source, for example:

```python
GOOD = json.dumps({
    "summary": "一个数字合并 puzzle",
    "suggestions": [{
        "category": "UX", "problem": "重开入口可以更明显",
        "suggestion": "在游戏面板中突出重开按钮", "priority": "中",
        "evidence": {"type": "source", "path": "js/game_manager.js",
                     "line_start": 9, "line_end": 9,
                     "excerpt": "  this.inputManager.on(\"move\", this.move.bind(this));"},
    }],
}, ensure_ascii=False)
```

Add analyzer cases: one valid source suggestion is retained; wrong excerpt is rejected; unknown path is rejected; valid behavior suggestion with a fake episode trace is retained; behavior suggestion without a trace is rejected. Assert `evidence_counts` and `rejected_suggestions` reason codes, not just list length.

- [ ] **Step 2: Run and verify RED**

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m10_analyze.py
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m11_evidence.py
```

Expected: valid structured evidence is ignored because current code requires `code_ref`; new count / trace assertions fail.

- [ ] **Step 3: Send complete structured observations**

Build:

```python
obs = {
    "stats": stats,
    "defect": detected[0] if detected else None,
    "render_note": getattr(episode, "render_note", "") if episode else "",
    "action_trace": getattr(episode, "action_trace", []) if episode else [],
}
```

Update the prompt to require `evidence` instead of free-form `code_ref`. Include both exact JSON shapes from the spec. State: source excerpts must copy full numbered lines; behavior ranges must use 1-based recorded steps; do not invent actions or hashes.

- [ ] **Step 4: Validate before constructing Suggestion**

For each dict in `suggestions`, call `validate_evidence`. Reject missing / unknown evidence and append a safe audit row:

```python
{"index": i, "reason": result.reason}
```

For valid evidence, set `code_ref = result.display`, `evidence = ref`, and `evidence_text = result.display`. Preserve the existing category / priority strings. Do not include rejected problem or suggestion text in the report.

- [ ] **Step 5: Render evidence and rejection disclosure**

Keep the heading “AI 建议·供参考”. For each accepted suggestion, render its `evidence_text` after the recommendation. When `rejected > 0`, add:

```text
另有 N 条建议因引用无法核验已丢弃（不会作为事实展示）。
```

When no suggestions remain, keep “本次未产出具体建议” and do not claim the source has no issues.

- [ ] **Step 6: Verify integration and controls**

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m11_evidence.py
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m10_analyze.py
```

Expected: RC=0 for both; the three historical failure classes are rejected and the positive controls survive.

---
