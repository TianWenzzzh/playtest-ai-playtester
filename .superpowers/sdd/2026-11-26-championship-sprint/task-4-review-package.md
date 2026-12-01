# Task 4 独立评审包
## 范围与基线
- 基线：Task 4 开始前快照；不含 Task 1/2/3 的既有候选。HEAD `157941ec35d525adea1d2d53ce5e4485492567e2`。
- 未 commit/push/deploy/publish；未读取凭据。
## 当前文件 SHA-256
- `playtest/analyze.py`: `38731aade4265af059497ff1ebac82d42149e25896016141a0676e35f3274775`; before `f995c86b4c482532e81b79dc8cb09b97201bf9d597322fa21d9c86a6fb74971d`- `tests/m10_analyze.py`: `54c43523bd436ca1c6dc7ac983c8e64165b8d846798178aab6a9e048f18abf8e`; before `6b6cc0b17439ca017d733497f0d7921a0b00b532c7c80bb590eb27f7e6a399b9`- `tests/m11_evidence.py`: `7596325c435cb0f5eedd441384c7b1576e9a8c0591902763c57b7a0d8067d381`; before `d73295f93aeada9733987b84fb7c1fa6c16c8fb59a7114617f709f3df9ea27df`
## Task 4 完整增量 diff
### playtest/analyze.py

```diff
--- a/playtest/analyze.py
+++ b/playtest/analyze.py
@@ -1,18 +1,19 @@
 """创作者面游戏分析：读码＋试玩观察 → LLM 人话体检报告。
 
 诚实口径（不可削弱）：
-  · 优化建议是 LLM 主观产出，每条标「AI 建议·供参考」，且必须带 code_ref（空则丢弃，防空泛幻觉）。
+  · 优化建议是 LLM 主观产出，每条标「AI 建议·供参考」，且只展示引用已核验的真实源码或动作轨迹。
   · 确定性报错/崩溃单独分区（来自 run_episode.defect，可复现）；无则如实写「未发现」（诚实负）。
   · 模型端点不可用 → degraded 标注，不伪装实跑。
   · 不冒领「AI 更会发现缺陷／试玩臂语义增量」（#36 实测负）。
 """
 from __future__ import annotations
 
+import json
 from dataclasses import dataclass, field
 from pathlib import Path
 from typing import Any
 
-from .evidence import numbered_sources, source_files
+from .evidence import _numbered_sources_with_context, source_files, validate_evidence
 from .llm import LLMClient, parse_json_object
 
 CATEGORIES = ("玩法", "平衡", "UX", "代码")
@@ -25,6 +26,8 @@
     suggestion: str
     priority: str
     code_ref: str
+    evidence: dict[str, Any] = field(default_factory=dict)
+    evidence_text: str = ""
 
 
 @dataclass
@@ -36,6 +39,8 @@
     degraded: bool = False
     degrade_reason: str = ""
     unconfigured: bool = False
+    rejected_suggestions: list[dict[str, Any]] = field(default_factory=list)
+    evidence_counts: dict[str, int] = field(default_factory=dict)
 
 
 def _read_sources(game_dir: Path, limit: int = 22000) -> str:
@@ -46,11 +51,18 @@
 
 def _prompt(sources: str, obs: dict) -> list:
     sys = ("你是资深游戏优化顾问。基于游戏源码与 AI 试玩观察，给出具体、可落地的优化建议。"
-           "只输出 JSON。每条建议必须带 code_ref（具体 文件:行 或 试玩第N步观察到的行为），不得空泛。"
+           "只输出 JSON。每条建议必须带 evidence，不得输出 code_ref，不得空泛。"
            "category 限于 玩法/平衡/UX/代码。建议是主观参考，不是缺陷断言。")
-    usr = (f"游戏源码:\n{sources}\n\nAI 试玩观察:\n{obs}\n\n"
+    usr = (f"游戏源码:\n{sources}\n\nAI 试玩观察:\n{json.dumps(obs, ensure_ascii=False)}\n\n"
+           "evidence 只能是以下两种精确 JSON 形状之一：\n"
+           '{"type": "source", "path": "js/game_manager.js", "line_start": 9, '
+           '"line_end": 9, "excerpt": ""}\n'
+           '{"type": "behavior", "start_step": 1, "end_step": 1, "relation": "changed"}\n'
+           "源码 excerpt 必须逐字复制完整编号行中 `行号: ` 后的内容，保留缩进与空行，不含行号。"
+           "behavior 的 start_step/end_step 使用从 1 开始的实际录制步骤；relation 只能是 changed 或 unchanged。"
+           "只能引用上面实际显示的源码和 action_trace 中真实连续的动作；不得编造动作或哈希。\n"
            '输出 JSON: {"summary":"一句话人话总结","suggestions":[{"category":"","problem":"",'
-           '"suggestion":"","priority":"高/中/低","code_ref":""}]}')
+           '"suggestion":"","priority":"高/中/低","evidence":{}}]}')
     return [{"role": "system", "content": sys}, {"role": "user", "content": usr}]
 
 
@@ -68,9 +80,11 @@
                               detected_issues=detected, play_stats=stats,
                               degraded=True, degrade_reason=client.cfg.reason_unavailable(),
                               unconfigured=True)
+    source_text, source_context = _numbered_sources_with_context(source_files(game_dir))
     obs = {"stats": stats, "defect": detected[0] if detected else None,
-           "render_note": getattr(episode, "render_note", "") if episode else ""}
-    raw = client.complete(_prompt(numbered_sources(source_files(game_dir)), obs), force_json=True, max_tokens=2000)
+           "render_note": getattr(episode, "render_note", "") if episode else "",
+           "action_trace": getattr(episode, "action_trace", []) if episode else []}
+    raw = client.complete(_prompt(source_text, obs), force_json=True, max_tokens=2000)
     data = parse_json_object(raw)
     if data is None:
         # 端点可用但调用失败（超时/HTTPError）或返回无法解析 ⇒ 降级标注，不静默空报告伪装实跑。
@@ -78,15 +92,25 @@
         return AnalysisReport(summary="（模型调用失败，仅给出确定性检测；优化建议暂不可用）",
                               detected_issues=detected, play_stats=stats,
                               degraded=True, degrade_reason=str(err)[:120])
+    submitted = data.get("suggestions", [])
+    if not isinstance(submitted, list):
+        submitted = []
     suggestions = []
-    for s in data.get("suggestions", []):
-        if not isinstance(s, dict) or not s.get("code_ref"):
+    rejected_suggestions = []
+    for i, item in enumerate(submitted):
+        ref = item.get("evidence") if isinstance(item, dict) else None
+        result = validate_evidence(ref, source_context, obs["action_trace"])
+        if not result.valid:
+            rejected_suggestions.append({"index": i, "reason": result.reason})
             continue
-        suggestions.append(Suggestion(str(s.get("category", "代码")), str(s.get("problem", "")),
-                                      str(s.get("suggestion", "")), str(s.get("priority", "中")),
-                                      str(s.get("code_ref", ""))))
+        suggestions.append(Suggestion(str(item.get("category", "代码")), str(item.get("problem", "")),
+                                      str(item.get("suggestion", "")), str(item.get("priority", "中")),
+                                      result.display, evidence=ref, evidence_text=result.display))
+    evidence_counts = {"submitted": len(submitted), "accepted": len(suggestions),
+                       "rejected": len(rejected_suggestions)}
     return AnalysisReport(summary=str(data.get("summary", "")), detected_issues=detected,
-                          suggestions=suggestions, play_stats=stats)
+                          suggestions=suggestions, play_stats=stats,
+                          rejected_suggestions=rejected_suggestions, evidence_counts=evidence_counts)
 
 
 def render_report_md(r: AnalysisReport, *, trial_completed: bool = True) -> str:
@@ -111,7 +135,17 @@
             lines.append(f"- ⚠️ 模型调用失败，优化建议暂不可用（{r.degrade_reason}）。")
     elif r.suggestions:
         for s in r.suggestions:
-            lines.append(f"- **[{s.category}·{s.priority}]** {s.problem} → {s.suggestion}（`{s.code_ref}`）")
+            lines.append(f"- **[{s.category}·{s.priority}]** {s.problem} → {s.suggestion}")
+            lines.append("")
+            lines.append("  依据已核验：")
+            lines.append("")
+            for line in (s.evidence_text or s.code_ref).splitlines():
+                lines.append(f"    {line}" if line else "")
+            lines.append("")
     else:
         lines.append("- 本次未产出具体建议。")
+    rejected = r.evidence_counts.get("rejected", len(r.rejected_suggestions))
+    if rejected:
+        lines.append("")
+        lines.append(f"另有 {rejected} 条建议因引用无法核验已丢弃（不会作为事实展示）。")
     return "\n".join(lines)```
### tests/m10_analyze.py

```diff
--- a/tests/m10_analyze.py
+++ b/tests/m10_analyze.py
@@ -1,22 +1,31 @@
-"""m10 · 创作者面游戏分析（analyze_game）：解析/空code_ref丢弃/降级/报告标注。"""
+"""m10 · 创作者面游戏分析：结构化证据、逐条配平、降级与安全报告渲染。"""
+import json
 import os
 import pathlib
 import sys
+from types import SimpleNamespace
 
 # 强制清 NO_PROXY：环境若含 [::1] 会让 gradio import 时 httpx 解析端口崩（InvalidURL ':1]'）。
 # 上传验证测试 import playtest.ui（含 gradio），须在 import 前覆盖而非 setdefault。
 os.environ["NO_PROXY"] = "127.0.0.1,localhost"
 os.environ["no_proxy"] = "127.0.0.1,localhost"
 sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
-from playtest.analyze import analyze_game, render_report_md
+from playtest.analyze import AnalysisReport, Suggestion, analyze_game, render_report_md
 
 GAMES = pathlib.Path(__file__).resolve().parent.parent / "games" / "2048" / "original"
+SOURCE_EVIDENCE = {
+    "type": "source", "path": "js/game_manager.js", "line_start": 9, "line_end": 9,
+    "excerpt": '  this.inputManager.on("move", this.move.bind(this));',
+}
+SOURCE_DISPLAY = ('js/game_manager.js:9-9\n'
+                  '  this.inputManager.on("move", this.move.bind(this));')
 
 
 class FakeClient:
     def __init__(self, payload, available=True):
         self._payload = payload
         self.last_max_tokens = None
+        self.last_messages = None
         self.cfg = type("C", (), {
             "available": lambda self: available,
             "reason_unavailable": lambda self: "缺 base_url/api_key",
@@ -24,25 +33,153 @@
 
     def complete(self, messages, force_json=False, max_tokens=None):
         self.last_max_tokens = max_tokens
+        self.last_messages = messages
         return self._payload
 
 
-GOOD = ('{"summary":"一个数字合并 puzzle","suggestions":[{"category":"UX","problem":"无撤销",'
-        '"suggestion":"加撤销按钮","priority":"中","code_ref":"js/game_manager.js:move"}]}')
+def source_item(evidence=None, *, problem="重开入口可以更明显", suggestion="在游戏面板中突出重开按钮"):
+    return {"category": "UX", "problem": problem, "suggestion": suggestion, "priority": "中",
+            "evidence": SOURCE_EVIDENCE if evidence is None else evidence}
+
+
+def payload(*suggestions):
+    return json.dumps({"summary": "一个数字合并 puzzle", "suggestions": list(suggestions)},
+                      ensure_ascii=False)
+
+
+GOOD = payload(source_item())
+REJECTION_DISCLOSURE = "另有 {n} 条建议因引用无法核验已丢弃（不会作为事实展示）。"
+
+
+def fake_episode(trace):
+    return SimpleNamespace(steps=len(trace), distinct_states=2, reached_over=False,
+                           reached_win=False, defect=None, render_note="", action_trace=trace)
+
+
+def assert_rejected(item, reason, rejected_text, *, episode=None):
+    r = analyze_game(GAMES, episode, FakeClient(payload(item)))
+    assert r.suggestions == []
+    assert r.evidence_counts == {"submitted": 1, "accepted": 0, "rejected": 1}
+    assert r.rejected_suggestions == [{"index": 0, "reason": reason}]
+    md = render_report_md(r)
+    assert rejected_text not in md
+    assert REJECTION_DISCLOSURE.format(n=1) in md
+    assert "本次未产出具体建议" in md
 
 
 def test_parse_valid():
     r = analyze_game(GAMES, None, FakeClient(GOOD))
     assert r.summary == "一个数字合并 puzzle"
-    assert len(r.suggestions) == 1 and r.suggestions[0].code_ref
-    assert not r.degraded
-
-
-def test_drop_empty_coderef():
-    bad = ('{"summary":"x","suggestions":[{"category":"UX","problem":"p","suggestion":"s",'
-           '"priority":"低","code_ref":""}]}')
-    r = analyze_game(GAMES, None, FakeClient(bad))
-    assert r.suggestions == []
+    assert len(r.suggestions) == 1 and not r.degraded
+    accepted = r.suggestions[0]
+    assert accepted.code_ref == SOURCE_DISPLAY
+    assert accepted.evidence == SOURCE_EVIDENCE
+    assert accepted.evidence_text == SOURCE_DISPLAY
+    assert r.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
+    assert r.rejected_suggestions == []
+
+
+def test_dataclass_defaults_preserve_positional_compatibility():
+    suggestion = Suggestion("UX", "p", "s", "中", "ref")
+    assert suggestion.evidence == {} and suggestion.evidence_text == ""
+    report = AnalysisReport("summary", ["issue"], [suggestion], {"steps": 1}, True, "reason", True)
+    assert report.degraded and report.unconfigured
+    assert report.rejected_suggestions == [] and report.evidence_counts == {}
+
+
+def test_reject_wrong_source_excerpt():
+    evidence = dict(SOURCE_EVIDENCE, excerpt='  this.inputManager.on("move", this.move);')
+    assert_rejected(source_item(evidence, problem="被拒错误摘录问题", suggestion="被拒错误摘录建议"),
+                    "source_excerpt_mismatch", "被拒错误摘录")
+
+
+def test_reject_source_outside_context():
+    evidence = dict(SOURCE_EVIDENCE, path="js/not_shown.js")
+    assert_rejected(source_item(evidence, problem="被拒未知路径问题", suggestion="被拒未知路径建议"),
+                    "source_not_in_context", "被拒未知路径")
+
+
+def test_reject_behavior_without_trace():
+    evidence = {"type": "behavior", "start_step": 1, "end_step": 1, "relation": "changed"}
+    assert_rejected(source_item(evidence, problem="被拒无轨迹问题", suggestion="被拒无轨迹建议"),
+                    "behavior_trace_unavailable", "被拒无轨迹")
+
+
+def test_reject_legacy_free_text_code_ref():
+    item = source_item(problem="被拒旧引用问题", suggestion="被拒旧引用建议")
+    del item["evidence"]
+    item["code_ref"] = "js/game_manager.js:move"
+    assert_rejected(item, "missing_evidence", "被拒旧引用")
+
+
+def test_reject_non_dict_suggestion():
+    assert_rejected("被拒非字典建议", "missing_evidence", "被拒非字典建议")
+
+
+def test_accept_behavior_evidence_from_episode_trace():
+    trace = [{"i": 0, "action": "wait", "hash_before": "sha256:a", "hash_after": "sha256:a"}]
+    evidence = {"type": "behavior", "start_step": 1, "end_step": 1, "relation": "unchanged"}
+    item = source_item(evidence, problem="等待时画面未变化", suggestion="补充等待反馈")
+    client = FakeClient(payload(item))
+    r = analyze_game(GAMES, fake_episode(trace), client)
+    assert r.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
+    assert r.rejected_suggestions == [] and len(r.suggestions) == 1
+    display = "steps 1-1 (unchanged): wait; sha256:a -> sha256:a"
+    assert r.suggestions[0].code_ref == display
+    assert r.suggestions[0].evidence_text == display
+    md = render_report_md(r)
+    assert "依据已核验" in md and f"\n    {display}" in md
+    prompt = client.last_messages[1]["content"]
+    assert '"action_trace": [' in prompt and '"action": "wait"' in prompt
+    assert '"type": "source"' in prompt and '"type": "behavior"' in prompt
+    assert '"start_step": 1' in prompt and '"relation": "changed"' in prompt
+    assert "不得编造" in prompt
+
+
+def test_mixed_suggestions_balance_and_render_only_verified_evidence():
+    wrong = source_item(dict(SOURCE_EVIDENCE, excerpt="wrong"),
+                        problem="被拒混合错误摘录问题", suggestion="被拒混合错误摘录建议")
+    unknown = source_item(dict(SOURCE_EVIDENCE, path="missing.js"),
+                          problem="被拒混合未知路径问题", suggestion="被拒混合未知路径建议")
+    no_trace = source_item({"type": "behavior", "start_step": 1, "end_step": 1,
+                            "relation": "changed"},
+                           problem="被拒混合无轨迹问题", suggestion="被拒混合无轨迹建议")
+    legacy = source_item(problem="被拒混合旧引用问题", suggestion="被拒混合旧引用建议")
+    del legacy["evidence"]
+    legacy["code_ref"] = "js/game_manager.js:move"
+    r = analyze_game(GAMES, None, FakeClient(payload(
+        source_item(problem="已核验重开入口问题", suggestion="已核验突出重开按钮"),
+        wrong, unknown, no_trace, legacy, "被拒混合非字典建议")))
+    assert r.evidence_counts == {"submitted": 6, "accepted": 1, "rejected": 5}
+    assert r.rejected_suggestions == [
+        {"index": 1, "reason": "source_excerpt_mismatch"},
+        {"index": 2, "reason": "source_not_in_context"},
+        {"index": 3, "reason": "behavior_trace_unavailable"},
+        {"index": 4, "reason": "missing_evidence"},
+        {"index": 5, "reason": "missing_evidence"},
+    ]
+    assert all(set(row) == {"index", "reason"} for row in r.rejected_suggestions)
+    md = render_report_md(r)
+    assert "已核验重开入口问题" in md and "已核验突出重开按钮" in md
+    assert "依据已核验" in md
+    assert "\n    " + SOURCE_DISPLAY.replace("\n", "\n    ") in md
+    assert "被拒混合" not in md
+    assert REJECTION_DISCLOSURE.format(n=5) in md
+
+
+def test_report_indents_untrusted_source_evidence_as_code():
+    import tempfile
+
+    with tempfile.TemporaryDirectory() as td:
+        root = pathlib.Path(td)
+        excerpt = '<img src=x onerror="alert(1)">'
+        (root / "upload.html").write_text(excerpt + "\n", encoding="utf-8")
+        evidence = {"type": "source", "path": "upload.html", "line_start": 1,
+                    "line_end": 1, "excerpt": excerpt}
+        r = analyze_game(root, None, FakeClient(payload(source_item(evidence))))
+        md = render_report_md(r)
+        assert r.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
+        assert f"\n    upload.html:1-1\n    {excerpt}" in md
 
 
 def test_degraded_when_unavailable():
@@ -66,7 +203,7 @@
 def test_report_md_labels_advice():
     r = analyze_game(GAMES, None, FakeClient(GOOD))
     md = render_report_md(r)
-    assert "供参考" in md and "撤销" in md
+    assert "供参考" in md and "重开" in md
 
 
 def test_report_md_honest_negative():
```
### tests/m11_evidence.py

```diff
--- a/tests/m11_evidence.py
+++ b/tests/m11_evidence.py
@@ -205,7 +205,7 @@
         assert list(files) == ["js/game_manager.js", "index.html", "style.css"]
 
 
-def test_analyze_prompt_receives_numbered_sources_without_report_wiring():
+def test_analyze_prompt_receives_numbered_sources():
     from playtest.analyze import analyze_game
 
     class FakeClient:
```

## task-4-brief.md
# Task 4 Brief: Ground Analyzer Suggestions and Render Verified Evidence

## 绑定约束
- 工作树：`D:\AI游戏比赛
epo-upload-safety`，分支 `fix/upload-safety-1123`。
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

## task-4-report.md
# Task 4 实施报告：Ground Analyzer Suggestions and Render Verified Evidence

## 结论

- 状态：完成。
- 工作树：`D:\AI游戏比赛\repo-upload-safety`；分支：`fix/upload-safety-1123`。
- 生产改动仅 `playtest/analyze.py`；测试改动为 `tests/m10_analyze.py`，另仅将 m11 一个过时测试名去掉 `without_report_wiring`，未改 validator 判据。
- 未 commit / push / deploy / publish；未派生子代理；未读取凭据；未修改其他任务候选。
- 最终 fresh GREEN：m11 RC=0、m10 RC=0、m0 RC=0、m2 RC=0；上下文负向探针 RC=0；`git diff --check` RC=0；四份相关 Python 文件字节空白检查 RC=0。

## 实现与裁决核对

1. `Suggestion` 原五字段顺序不变，末尾追加 `evidence: dict[str, Any] = field(default_factory=dict)` 与 `evidence_text: str = ""`。
2. `AnalysisReport` 原字段顺序不变，末尾追加 `rejected_suggestions` 与 `evidence_counts` 默认工厂字段。
3. `analyze_game()` 在可用模型路径上仅调用一次 `_numbered_sources_with_context(source_files(game_dir))`；返回的 `source_text` 进入 prompt，同一个 `source_context` 进入 `validate_evidence()`。不再把完整 `source_files()` 映射传给核验器。
4. `obs` 增加 `action_trace`，只读已有 `episode.action_trace`；无 episode 或属性时为空列表。 analyzer 不推进浏览器。
5. prompt 给出 source / behavior 两个精确 JSON 形状，要求源码 excerpt 逐字复制 `行号: ` 后的完整内容并保留缩进/空行；behavior 使用 1-based 真实录制步骤；明确不得编造动作或哈希；不再要求或接受自由文本 `code_ref` 作为依据。
6. 每个原始 suggestion 条目都调用 validator。非 dict 条目以 `None` 进入 validator，因此拒绝为 `missing_evidence`。每个条目恰好进入 accepted 或 rejected。
7. accepted 的 `code_ref` 与 `evidence_text` 都直接使用 `EvidenceValidation.display`；`evidence` 保存已核验的结构化引用。
8. rejected 审计行只有 `{"index": i, "reason": result.reason}`。被拒 problem / suggestion / 非 dict 文本不进入 `AnalysisReport.suggestions` 或审计行，也不会渲染。
9. 报告保留“AI 建议·供参考”；accepted 建议显示“依据已核验”，证据逐行缩进四空格形成 Markdown 代码块，上传源码 HTML 不作为 HTML 标记执行。
10. rejected > 0 时披露固定句式：`另有 N 条建议因引用无法核验已丢弃（不会作为事实展示）。`；无 accepted 时仍显示“本次未产出具体建议”。

## TDD RED 证据

### 主命令与真实 RC

在仓库根目录执行：

```bash
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
../.venv/Scripts/python.exe tests/m10_analyze.py > .superpowers/sdd/2026-11-26-championship-sprint/task-4-red-m10.log 2>&1
rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-4-red-m10.rc; exit "$rc"
```

| 套件 | 真实 RC | 日志 | 判定 |
|---|---:|---|---|
| m10 | 1 | `task-4-red-m10.log` | 预期 RED |
| m11 | 0 | `task-4-red-m11.log` | Task 3 validator 控制项基线通过 |

m10 首个失败：

```text
File "tests/m10_analyze.py", line 73, in test_parse_valid
    assert len(r.suggestions) == 1 and not r.degraded
AssertionError
```

根因是旧生产路径只接受模型自由文本 `code_ref`，真实结构化 source evidence 被忽略，不是夹具或语法错误。另用内存逐项调用确认全部 10 个新增测试在生产代码改动前均按新接口失败：7 个缺少 `evidence_counts`、1 个缺少 `Suggestion.evidence`、2 个行为断言失败；真实 `game_manager.js` 第 9 行与 fixture excerpt 逐字相等。

m11 的 RED 阶段 RC=0 是正确控制结果：Task 3 validator 已实现，本任务只改其过时测试名，不能伪造 validator RED。

## GREEN 证据

### 最终 fresh 命令与真实 RC

```bash
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
../.venv/Scripts/python.exe tests/m11_evidence.py > .superpowers/sdd/2026-11-26-championship-sprint/task-4-green-m11.log 2>&1
rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-4-green-m11.rc; exit "$rc"
```

```bash
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
../.venv/Scripts/python.exe tests/m10_analyze.py > .superpowers/sdd/2026-11-26-championship-sprint/task-4-green-m10.log 2>&1
rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-4-green-m10.rc; exit "$rc"
```

```bash
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
../.venv/Scripts/python.exe tests/m0_smoke.py > .superpowers/sdd/2026-11-26-championship-sprint/task-4-green-m0.log 2>&1
rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-4-green-m0.rc; exit "$rc"
```

```bash
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
../.venv/Scripts/python.exe tests/m2_fix.py > .superpowers/sdd/2026-11-26-championship-sprint/task-4-green-m2.log 2>&1
rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-4-green-m2.rc; exit "$rc"
```

### 测试矩阵

| 检查 | 覆盖 | 实测结果 | RC | 证据 |
|---|---|---|---:|---|
| m11 | 结构化 validator、上下文预算、正负控制、numbered prompt | 16 PASS | 0 | `task-4-green-m11.log/.rc` |
| m10 | analyzer 接线、五类拒绝、行为正例、配平、披露、HTML 证据缩进、既有上传/试玩回归 | 46 PASS；4 个 Linux-only NOT_RUN | 0 | `task-4-green-m10.log/.rc` |
| m0 | 探针、确定性、轨迹、复现包、渲染后端等 smoke | 38 PASS checks | 0 | `task-4-green-m0.log/.rc` |
| m2 | 修复闭环、锚点、负控、回归、ingestion | 33 PASS checks | 0 | `task-4-green-m2.log/.rc` |
| Task 4 focused | 10 个新增 analyzer 测试 | 10 PASS | 0 | 本次命令输出；随后包含于 fresh m10 |
| 上下文负向探针 | 真实但未显示的 `js/tile.js` 引用 | 按预期拒绝 `source_not_in_context` | 0 | `task-4-context-negative.log/.rc` |
| `git diff --check` | 全部 tracked candidate diff | 无输出，即无 whitespace error | 0 | `task-4-diff-check.log/.rc` |
| 字节空白检查 | analyze / m10 / evidence / m11 | 4 PASS；无行尾空格或 tab | 0 | `task-4-byte-whitespace.log/.rc` |

### 关键断言读数

- 单条合法 source：`submitted=1, accepted=1, rejected=0`；`code_ref == evidence_text == "js/game_manager.js:9-9\n  this.inputManager.on(\"move\", this.move.bind(this));"`。
- 单条错 excerpt：`1/0/1`，rejected=`[{"index": 0, "reason": "source_excerpt_mismatch"}]`。
- 单条未知 path：`1/0/1`，reason=`source_not_in_context`。
- 单条无 trace behavior：`1/0/1`，reason=`behavior_trace_unavailable`。
- 单条仅旧 `code_ref`：`1/0/1`，reason=`missing_evidence`。
- 单条非 dict suggestion：`1/0/1`，reason=`missing_evidence`。
- 混合 6 条：`submitted=6, accepted=1, rejected=5`；index/reason 分别为 `1/source_excerpt_mismatch`、`2/source_not_in_context`、`3/behavior_trace_unavailable`、`4/missing_evidence`、`5/missing_evidence`；所有审计行键集合严格为 `{index, reason}`。
- 合法 fake episode behavior：`1/1/0`，display=`steps 1-1 (unchanged): wait; sha256:a -> sha256:a`；prompt 含真实 `action_trace`，报告含缩进证据。
- HTML 负例：`upload.html:1-1` 与 `<img src=x onerror="alert(1)">` 都作为四空格缩进代码行出现。

### 首次 GREEN 尝试（如实保留）

首次 m10 GREEN RC=1，证据保存为 `task-4-green-m10-attempt1.log/.rc`。失败是测试把 `code_ref` 错写为仅 `js/game_manager.js:9-9`；brief 明确要求 `code_ref = result.display`，实际 display 还包含 excerpt。将测试期望修正为完整 `SOURCE_DISPLAY` 后，focused run 又发现多行 source 的正文断言未计入四空格缩进；同样只修正测试期望，生产实现未为这两处测试期望改动。最终 fresh m10 RC=0。

## 独立上下文负向探针

探针使用真实 `games/2048/original/js/tile.js` 第 1 行：

```text
function Tile(position, value) {
```

该引用对完整 `source_files()` 有效，但默认 22000 字符 prompt 的可见文件为：

```text
js/application.js
js/game_manager.js
js/grid.js
js/html_actuator.js
js/keyboard_input_manager.js
js/local_storage_manager.js
```

其中 `js/tile.js` 不在可见上下文。探针在内存 monkeypatch client 返回这条真实 tile evidence，并用 wraps 记录 context builder 调用次数；不修改磁盘源码。

实测输出：

```json
{"context_builder_calls": 1, "disclosure_rendered": true, "evidence_counts": {"accepted": 0, "rejected": 1, "submitted": 1}, "full_source_valid": true, "probe": "hidden_but_real_tile_source", "rejected_suggestions": [{"index": 0, "reason": "source_not_in_context"}], "rejected_text_rendered": false, "tile_visible_in_prompt": false}
```

这同时证明：完整源码中的真实引用不能绕过 prompt 预算；text/context 同源；context builder 每次分析只调用一次；被拒证据文本不进入正文。

## 文件 SHA-256

| 文件 | SHA-256 |
|---|---|
| `playtest/analyze.py` | `38731aade4265af059497ff1ebac82d42149e25896016141a0676e35f3274775` |
| `tests/m10_analyze.py` | `54c43523bd436ca1c6dc7ac983c8e64165b8d846798178aab6a9e048f18abf8e` |
| `playtest/evidence.py`（Task 3 保留） | `966fb6e64a7f04b698db654453039c35cf16cda4f87ed818d45639ec4d7d4d3d` |
| `tests/m11_evidence.py`（仅测试名） | `7596325c435cb0f5eedd441384c7b1576e9a8c0591902763c57b7a0d8067d381` |
| `task-4-before/playtest/analyze.py` | `f995c86b4c482532e81b79dc8cb09b97201bf9d597322fa21d9c86a6fb74971d` |
| `task-4-before/tests/m10_analyze.py` | `6b6cc0b17439ca017d733497f0d7921a0b00b532c7c80bb590eb27f7e6a399b9` |
| `games/2048/original/js/game_manager.js` | `b02baa6b75f8c8cad8606e680b6f73b7c843c61e3a643ee48410022499a649f0` |
| `games/2048/original/js/tile.js` | `13699e51d62179a6d36874108831a29901a98d6e11329918e64cfb5ee82d58e3` |

## 精确任务专属 diff

以下 diff 只相对 `task-4-before`，不计入 Task 1/2/3 候选变化。生成命令：

```bash
git diff --no-index -- .superpowers/sdd/2026-11-26-championship-sprint/task-4-before/playtest/analyze.py playtest/analyze.py > .superpowers/sdd/2026-11-26-championship-sprint/task-4-analyze.diff
git diff --no-index -- .superpowers/sdd/2026-11-26-championship-sprint/task-4-before/tests/m10_analyze.py tests/m10_analyze.py > .superpowers/sdd/2026-11-26-championship-sprint/task-4-m10.diff
```

两条 diff 命令真实 RC 均为 1，表示 no-index 发现差异，不是 whitespace 失败；分别记录于 `task-4-analyze.diff.rc` / `task-4-m10.diff.rc`。

### `playtest/analyze.py`

```diff
diff --git a/.superpowers/sdd/2026-11-26-championship-sprint/task-4-before/playtest/analyze.py b/playtest/analyze.py
index 6e5fbf4..01e77e6 100644
--- a/.superpowers/sdd/2026-11-26-championship-sprint/task-4-before/playtest/analyze.py
+++ b/playtest/analyze.py
@@ -1,18 +1,19 @@
 """创作者面游戏分析：读码＋试玩观察 → LLM 人话体检报告。
 
 诚实口径（不可削弱）：
-  · 优化建议是 LLM 主观产出，每条标「AI 建议·供参考」，且必须带 code_ref（空则丢弃，防空泛幻觉）。
+  · 优化建议是 LLM 主观产出，每条标「AI 建议·供参考」，且只展示引用已核验的真实源码或动作轨迹。
   · 确定性报错/崩溃单独分区（来自 run_episode.defect，可复现）；无则如实写「未发现」（诚实负）。
   · 模型端点不可用 → degraded 标注，不伪装实跑。
   · 不冒领「AI 更会发现缺陷／试玩臂语义增量」（#36 实测负）。
 """
 from __future__ import annotations
 
+import json
 from dataclasses import dataclass, field
 from pathlib import Path
 from typing import Any
 
-from .evidence import numbered_sources, source_files
+from .evidence import _numbered_sources_with_context, source_files, validate_evidence
 from .llm import LLMClient, parse_json_object
 
 CATEGORIES = ("玩法", "平衡", "UX", "代码")
@@ -25,6 +26,8 @@ class Suggestion:
     suggestion: str
     priority: str
     code_ref: str
+    evidence: dict[str, Any] = field(default_factory=dict)
+    evidence_text: str = ""
 
 
 @dataclass
@@ -36,6 +39,8 @@ class AnalysisReport:
     degraded: bool = False
     degrade_reason: str = ""
     unconfigured: bool = False
+    rejected_suggestions: list[dict[str, Any]] = field(default_factory=list)
+    evidence_counts: dict[str, int] = field(default_factory=dict)
 
 
 def _read_sources(game_dir: Path, limit: int = 22000) -> str:
@@ -46,11 +51,18 @@ def _read_sources(game_dir: Path, limit: int = 22000) -> str:
 
 def _prompt(sources: str, obs: dict) -> list:
     sys = ("你是资深游戏优化顾问。基于游戏源码与 AI 试玩观察，给出具体、可落地的优化建议。"
-           "只输出 JSON。每条建议必须带 code_ref（具体 文件:行 或 试玩第N步观察到的行为），不得空泛。"
+           "只输出 JSON。每条建议必须带 evidence，不得输出 code_ref，不得空泛。"
            "category 限于 玩法/平衡/UX/代码。建议是主观参考，不是缺陷断言。")
-    usr = (f"游戏源码:\n{sources}\n\nAI 试玩观察:\n{obs}\n\n"
+    usr = (f"游戏源码:\n{sources}\n\nAI 试玩观察:\n{json.dumps(obs, ensure_ascii=False)}\n\n"
+           "evidence 只能是以下两种精确 JSON 形状之一：\n"
+           '{"type": "source", "path": "js/game_manager.js", "line_start": 9, '
+           '"line_end": 9, "excerpt": ""}\n'
+           '{"type": "behavior", "start_step": 1, "end_step": 1, "relation": "changed"}\n'
+           "源码 excerpt 必须逐字复制完整编号行中 `行号: ` 后的内容，保留缩进与空行，不含行号。"
+           "behavior 的 start_step/end_step 使用从 1 开始的实际录制步骤；relation 只能是 changed 或 unchanged。"
+           "只能引用上面实际显示的源码和 action_trace 中真实连续的动作；不得编造动作或哈希。\n"
            '输出 JSON: {"summary":"一句话人话总结","suggestions":[{"category":"","problem":"",'
-           '"suggestion":"","priority":"高/中/低","code_ref":""}]}')
+           '"suggestion":"","priority":"高/中/低","evidence":{}}]}')
     return [{"role": "system", "content": sys}, {"role": "user", "content": usr}]
 
 
@@ -68,9 +80,11 @@ def analyze_game(game_dir: Path, episode: Any, client: LLMClient) -> AnalysisRep
                               detected_issues=detected, play_stats=stats,
                               degraded=True, degrade_reason=client.cfg.reason_unavailable(),
                               unconfigured=True)
+    source_text, source_context = _numbered_sources_with_context(source_files(game_dir))
     obs = {"stats": stats, "defect": detected[0] if detected else None,
-           "render_note": getattr(episode, "render_note", "") if episode else ""}
-    raw = client.complete(_prompt(numbered_sources(source_files(game_dir)), obs), force_json=True, max_tokens=2000)
+           "render_note": getattr(episode, "render_note", "") if episode else "",
+           "action_trace": getattr(episode, "action_trace", []) if episode else []}
+    raw = client.complete(_prompt(source_text, obs), force_json=True, max_tokens=2000)
     data = parse_json_object(raw)
     if data is None:
         # 端点可用但调用失败（超时/HTTPError）或返回无法解析 ⇒ 降级标注，不静默空报告伪装实跑。
@@ -78,15 +92,25 @@ def analyze_game(game_dir: Path, episode: Any, client: LLMClient) -> AnalysisRep
         return AnalysisReport(summary="（模型调用失败，仅给出确定性检测；优化建议暂不可用）",
                               detected_issues=detected, play_stats=stats,
                               degraded=True, degrade_reason=str(err)[:120])
+    submitted = data.get("suggestions", [])
+    if not isinstance(submitted, list):
+        submitted = []
     suggestions = []
-    for s in data.get("suggestions", []):
-        if not isinstance(s, dict) or not s.get("code_ref"):
+    rejected_suggestions = []
+    for i, item in enumerate(submitted):
+        ref = item.get("evidence") if isinstance(item, dict) else None
+        result = validate_evidence(ref, source_context, obs["action_trace"])
+        if not result.valid:
+            rejected_suggestions.append({"index": i, "reason": result.reason})
             continue
-        suggestions.append(Suggestion(str(s.get("category", "代码")), str(s.get("problem", "")),
-                                      str(s.get("suggestion", "")), str(s.get("priority", "中")),
-                                      str(s.get("code_ref", ""))))
+        suggestions.append(Suggestion(str(item.get("category", "代码")), str(item.get("problem", "")),
+                                      str(item.get("suggestion", "")), str(item.get("priority", "中")),
+                                      result.display, evidence=ref, evidence_text=result.display))
+    evidence_counts = {"submitted": len(submitted), "accepted": len(suggestions),
+                       "rejected": len(rejected_suggestions)}
     return AnalysisReport(summary=str(data.get("summary", "")), detected_issues=detected,
-                          suggestions=suggestions, play_stats=stats)
+                          suggestions=suggestions, play_stats=stats,
+                          rejected_suggestions=rejected_suggestions, evidence_counts=evidence_counts)
 
 
 def render_report_md(r: AnalysisReport, *, trial_completed: bool = True) -> str:
@@ -111,7 +135,17 @@ def render_report_md(r: AnalysisReport, *, trial_completed: bool = True) -> str:
             lines.append(f"- ⚠️ 模型调用失败，优化建议暂不可用（{r.degrade_reason}）。")
     elif r.suggestions:
         for s in r.suggestions:
-            lines.append(f"- **[{s.category}·{s.priority}]** {s.problem} → {s.suggestion}（`{s.code_ref}`）")
+            lines.append(f"- **[{s.category}·{s.priority}]** {s.problem} → {s.suggestion}")
+            lines.append("")
+            lines.append("  依据已核验：")
+            lines.append("")
+            for line in (s.evidence_text or s.code_ref).splitlines():
+                lines.append(f"    {line}" if line else "")
+            lines.append("")
     else:
         lines.append("- 本次未产出具体建议。")
+    rejected = r.evidence_counts.get("rejected", len(r.rejected_suggestions))
+    if rejected:
+        lines.append("")
+        lines.append(f"另有 {rejected} 条建议因引用无法核验已丢弃（不会作为事实展示）。")
     return "\n".join(lines)
\ No newline at end of file
```

### `tests/m10_analyze.py`

```diff
diff --git a/.superpowers/sdd/2026-11-26-championship-sprint/task-4-before/tests/m10_analyze.py b/tests/m10_analyze.py
index be2123d..1f32a18 100644
--- a/.superpowers/sdd/2026-11-26-championship-sprint/task-4-before/tests/m10_analyze.py
+++ b/tests/m10_analyze.py
@@ -1,22 +1,31 @@
-"""m10 · 创作者面游戏分析（analyze_game）：解析/空code_ref丢弃/降级/报告标注。"""
+"""m10 · 创作者面游戏分析：结构化证据、逐条配平、降级与安全报告渲染。"""
+import json
 import os
 import pathlib
 import sys
+from types import SimpleNamespace
 
 # 强制清 NO_PROXY：环境若含 [::1] 会让 gradio import 时 httpx 解析端口崩（InvalidURL ':1]'）。
 # 上传验证测试 import playtest.ui（含 gradio），须在 import 前覆盖而非 setdefault。
 os.environ["NO_PROXY"] = "127.0.0.1,localhost"
 os.environ["no_proxy"] = "127.0.0.1,localhost"
 sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
-from playtest.analyze import analyze_game, render_report_md
+from playtest.analyze import AnalysisReport, Suggestion, analyze_game, render_report_md
 
 GAMES = pathlib.Path(__file__).resolve().parent.parent / "games" / "2048" / "original"
+SOURCE_EVIDENCE = {
+    "type": "source", "path": "js/game_manager.js", "line_start": 9, "line_end": 9,
+    "excerpt": '  this.inputManager.on("move", this.move.bind(this));',
+}
+SOURCE_DISPLAY = ('js/game_manager.js:9-9\n'
+                  '  this.inputManager.on("move", this.move.bind(this));')
 
 
 class FakeClient:
     def __init__(self, payload, available=True):
         self._payload = payload
         self.last_max_tokens = None
+        self.last_messages = None
         self.cfg = type("C", (), {
             "available": lambda self: available,
             "reason_unavailable": lambda self: "缺 base_url/api_key",
@@ -24,25 +33,153 @@ class FakeClient:
 
     def complete(self, messages, force_json=False, max_tokens=None):
         self.last_max_tokens = max_tokens
+        self.last_messages = messages
         return self._payload
 
 
-GOOD = ('{"summary":"一个数字合并 puzzle","suggestions":[{"category":"UX","problem":"无撤销",'
-        '"suggestion":"加撤销按钮","priority":"中","code_ref":"js/game_manager.js:move"}]}')
+def source_item(evidence=None, *, problem="重开入口可以更明显", suggestion="在游戏面板中突出重开按钮"):
+    return {"category": "UX", "problem": problem, "suggestion": suggestion, "priority": "中",
+            "evidence": SOURCE_EVIDENCE if evidence is None else evidence}
+
+
+def payload(*suggestions):
+    return json.dumps({"summary": "一个数字合并 puzzle", "suggestions": list(suggestions)},
+                      ensure_ascii=False)
+
+
+GOOD = payload(source_item())
+REJECTION_DISCLOSURE = "另有 {n} 条建议因引用无法核验已丢弃（不会作为事实展示）。"
+
+
+def fake_episode(trace):
+    return SimpleNamespace(steps=len(trace), distinct_states=2, reached_over=False,
+                           reached_win=False, defect=None, render_note="", action_trace=trace)
+
+
+def assert_rejected(item, reason, rejected_text, *, episode=None):
+    r = analyze_game(GAMES, episode, FakeClient(payload(item)))
+    assert r.suggestions == []
+    assert r.evidence_counts == {"submitted": 1, "accepted": 0, "rejected": 1}
+    assert r.rejected_suggestions == [{"index": 0, "reason": reason}]
+    md = render_report_md(r)
+    assert rejected_text not in md
+    assert REJECTION_DISCLOSURE.format(n=1) in md
+    assert "本次未产出具体建议" in md
 
 
 def test_parse_valid():
     r = analyze_game(GAMES, None, FakeClient(GOOD))
     assert r.summary == "一个数字合并 puzzle"
-    assert len(r.suggestions) == 1 and r.suggestions[0].code_ref
-    assert not r.degraded
+    assert len(r.suggestions) == 1 and not r.degraded
+    accepted = r.suggestions[0]
+    assert accepted.code_ref == SOURCE_DISPLAY
+    assert accepted.evidence == SOURCE_EVIDENCE
+    assert accepted.evidence_text == SOURCE_DISPLAY
+    assert r.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
+    assert r.rejected_suggestions == []
 
 
-def test_drop_empty_coderef():
-    bad = ('{"summary":"x","suggestions":[{"category":"UX","problem":"p","suggestion":"s",'
-           '"priority":"低","code_ref":""}]}')
-    r = analyze_game(GAMES, None, FakeClient(bad))
-    assert r.suggestions == []
+def test_dataclass_defaults_preserve_positional_compatibility():
+    suggestion = Suggestion("UX", "p", "s", "中", "ref")
+    assert suggestion.evidence == {} and suggestion.evidence_text == ""
+    report = AnalysisReport("summary", ["issue"], [suggestion], {"steps": 1}, True, "reason", True)
+    assert report.degraded and report.unconfigured
+    assert report.rejected_suggestions == [] and report.evidence_counts == {}
+
+
+def test_reject_wrong_source_excerpt():
+    evidence = dict(SOURCE_EVIDENCE, excerpt='  this.inputManager.on("move", this.move);')
+    assert_rejected(source_item(evidence, problem="被拒错误摘录问题", suggestion="被拒错误摘录建议"),
+                    "source_excerpt_mismatch", "被拒错误摘录")
+
+
+def test_reject_source_outside_context():
+    evidence = dict(SOURCE_EVIDENCE, path="js/not_shown.js")
+    assert_rejected(source_item(evidence, problem="被拒未知路径问题", suggestion="被拒未知路径建议"),
+                    "source_not_in_context", "被拒未知路径")
+
+
+def test_reject_behavior_without_trace():
+    evidence = {"type": "behavior", "start_step": 1, "end_step": 1, "relation": "changed"}
+    assert_rejected(source_item(evidence, problem="被拒无轨迹问题", suggestion="被拒无轨迹建议"),
+                    "behavior_trace_unavailable", "被拒无轨迹")
+
+
+def test_reject_legacy_free_text_code_ref():
+    item = source_item(problem="被拒旧引用问题", suggestion="被拒旧引用建议")
+    del item["evidence"]
+    item["code_ref"] = "js/game_manager.js:move"
+    assert_rejected(item, "missing_evidence", "被拒旧引用")
+
+
+def test_reject_non_dict_suggestion():
+    assert_rejected("被拒非字典建议", "missing_evidence", "被拒非字典建议")
+
+
+def test_accept_behavior_evidence_from_episode_trace():
+    trace = [{"i": 0, "action": "wait", "hash_before": "sha256:a", "hash_after": "sha256:a"}]
+    evidence = {"type": "behavior", "start_step": 1, "end_step": 1, "relation": "unchanged"}
+    item = source_item(evidence, problem="等待时画面未变化", suggestion="补充等待反馈")
+    client = FakeClient(payload(item))
+    r = analyze_game(GAMES, fake_episode(trace), client)
+    assert r.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
+    assert r.rejected_suggestions == [] and len(r.suggestions) == 1
+    display = "steps 1-1 (unchanged): wait; sha256:a -> sha256:a"
+    assert r.suggestions[0].code_ref == display
+    assert r.suggestions[0].evidence_text == display
+    md = render_report_md(r)
+    assert "依据已核验" in md and f"\n    {display}" in md
+    prompt = client.last_messages[1]["content"]
+    assert '"action_trace": [' in prompt and '"action": "wait"' in prompt
+    assert '"type": "source"' in prompt and '"type": "behavior"' in prompt
+    assert '"start_step": 1' in prompt and '"relation": "changed"' in prompt
+    assert "不得编造" in prompt
+
+
+def test_mixed_suggestions_balance_and_render_only_verified_evidence():
+    wrong = source_item(dict(SOURCE_EVIDENCE, excerpt="wrong"),
+                        problem="被拒混合错误摘录问题", suggestion="被拒混合错误摘录建议")
+    unknown = source_item(dict(SOURCE_EVIDENCE, path="missing.js"),
+                          problem="被拒混合未知路径问题", suggestion="被拒混合未知路径建议")
+    no_trace = source_item({"type": "behavior", "start_step": 1, "end_step": 1,
+                            "relation": "changed"},
+                           problem="被拒混合无轨迹问题", suggestion="被拒混合无轨迹建议")
+    legacy = source_item(problem="被拒混合旧引用问题", suggestion="被拒混合旧引用建议")
+    del legacy["evidence"]
+    legacy["code_ref"] = "js/game_manager.js:move"
+    r = analyze_game(GAMES, None, FakeClient(payload(
+        source_item(problem="已核验重开入口问题", suggestion="已核验突出重开按钮"),
+        wrong, unknown, no_trace, legacy, "被拒混合非字典建议")))
+    assert r.evidence_counts == {"submitted": 6, "accepted": 1, "rejected": 5}
+    assert r.rejected_suggestions == [
+        {"index": 1, "reason": "source_excerpt_mismatch"},
+        {"index": 2, "reason": "source_not_in_context"},
+        {"index": 3, "reason": "behavior_trace_unavailable"},
+        {"index": 4, "reason": "missing_evidence"},
+        {"index": 5, "reason": "missing_evidence"},
+    ]
+    assert all(set(row) == {"index", "reason"} for row in r.rejected_suggestions)
+    md = render_report_md(r)
+    assert "已核验重开入口问题" in md and "已核验突出重开按钮" in md
+    assert "依据已核验" in md
+    assert "\n    " + SOURCE_DISPLAY.replace("\n", "\n    ") in md
+    assert "被拒混合" not in md
+    assert REJECTION_DISCLOSURE.format(n=5) in md
+
+
+def test_report_indents_untrusted_source_evidence_as_code():
+    import tempfile
+
+    with tempfile.TemporaryDirectory() as td:
+        root = pathlib.Path(td)
+        excerpt = '<img src=x onerror="alert(1)">'
+        (root / "upload.html").write_text(excerpt + "\n", encoding="utf-8")
+        evidence = {"type": "source", "path": "upload.html", "line_start": 1,
+                    "line_end": 1, "excerpt": excerpt}
+        r = analyze_game(root, None, FakeClient(payload(source_item(evidence))))
+        md = render_report_md(r)
+        assert r.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
+        assert f"\n    upload.html:1-1\n    {excerpt}" in md
 
 
 def test_degraded_when_unavailable():
@@ -66,7 +203,7 @@ def test_degraded_on_complete_none():
 def test_report_md_labels_advice():
     r = analyze_game(GAMES, None, FakeClient(GOOD))
     md = render_report_md(r)
-    assert "供参考" in md and "撤销" in md
+    assert "供参考" in md and "重开" in md
 
 
 def test_report_md_honest_negative():
```

### `tests/m11_evidence.py`（唯一改动：过时测试名）

```diff
-def test_analyze_prompt_receives_numbered_sources_without_report_wiring():
+def test_analyze_prompt_receives_numbered_sources():
```

## 限制与 concerns

- validator 只证明引用事实存在且连续，不判断建议主观正确性；accepted 不等于建议一定有益。
- analyzer 集成测试使用 FakeClient 控制模型返回，未调用真实模型端点，因此不声称真实模型会稳定遵循 prompt；真实端点行为仍需后续 Task 5/6 验收。
- 本任务验证的是 Markdown 文本层：证据以四空格缩进代码块输出，并断言 HTML 源码行缩进；未做 Gradio 浏览器像素级视觉验收。
- Windows 上 m10 的 4 个 Linux-only 测试按既有规则 NOT_RUN；其余 46 项通过。m10 日志含 2 条既有 Gradio 6 `Blocks(head=...)` UserWarning，来自未改动的 `playtest/ui.py`，不是失败。
- 默认源码预算故意不显示 `js/tile.js`；即使引用真实完整源码，也会以 `source_not_in_context` 拒绝。这是防“模型没看到却假装看到”的预期行为。
- 模型 `summary` 仍是自由文本，本任务 grounding 约束按 brief 仅作用于 suggestions；未新增 summary 事实核验。
- 无阻塞性 concern；上述限制均为本任务边界或环境已知项。

## task-4-byte-whitespace.log

```text
PASS playtest/analyze.py bytes=8208 final_newline=False
PASS tests/m10_analyze.py bytes=43122 final_newline=False
PASS playtest/evidence.py bytes=6369 final_newline=True
PASS tests/m11_evidence.py bytes=10648 final_newline=True
```

## task-4-context-negative.log

```text
{"context_builder_calls": 1, "disclosure_rendered": true, "evidence_counts": {"accepted": 0, "rejected": 1, "submitted": 1}, "full_source_valid": true, "probe": "hidden_but_real_tile_source", "rejected_suggestions": [{"index": 0, "reason": "source_not_in_context"}], "rejected_text_rendered": false, "tile_visible_in_prompt": false}
```

## task-4-diff-check.log

```text
```

## task-4-green-m0.log

```text
== 1. 探针注入与模式 ==
  PASS  probe 模式 = registered  [registered]
  PASS  动作空间非空  [jump,wait]
  PASS  同种子 reset 得到同初始状态  [sha256:45ee77529c8ace09b]
  PASS  换种子得到不同初始状态
== 2. 确定性：同 (seed, 动作序列) 两次独立进程逐帧哈希全等 ==
  PASS  两次独立浏览器实例的哈希序列逐值相等  [11 帧]
     45ee77 7647aa 3f629e 3f629e fa6106 7c1e50 7c1e50 7c1e50 7c1e50 7c1e50 7c1e50
== 3. 虚拟时钟真的在控制时间（不是墙钟） ==
  PASS  不推进时时钟不动  [10]
  PASS  时钟 advance(30) 恰好 +30 帧  [10->40]
  PASS  env 推进规则可复现且不小于请求帧数  [[34, 34]]
== 4. 种子真的在控制随机 ==
  PASS  同种子 → 同平台布局
  PASS  换种子 → 不同关卡布局
== 5. 探索器开火 + 复现包回放校验 ==
  PASS  探索器发现缺陷  [probes=1]
  PASS  EpisodeResult 暴露原始动作轨迹  [trace=8 pack=8]
     缺陷类型: unwinnable
     签名: unwinnable@fa610641321a|terminals=2|horizon=12
     证据: {"cooldown": 0, "dead": false, "hp": 1, "level": 1, "maxGap": 6, "nextGap": 4, "reach": 3, "score": 13, "total": 11, "won": false}
     回放校验: {"replayed": true, "initial_hash_matched": true, "steps_matched": 8, "steps_total": 8, "hashes_match": true, "mismatch": null, "timed_out": false, "timeout_seconds": 120, "storage_injected": false, "determinism_class": {"level": "bit_reproducible", "claim": "同一 (初始状态, 种子, 动作序列) 在新实例里逐帧哈希全等"}}
  PASS  复现包在新实例里逐帧哈希全等  [8/8]
     落盘: D:\AI游戏比赛\repo-upload-safety\out\m0-cee30306021d9582.json
== 5b. 包身份：pack_id 必须绑住输入，且两次独立录制给出同一枚 ==
  PASS  同一 (url, seed, 策略) 两次独立录制 → pack_id 逐字相同  [cee30306021d9582 vs cee30306021d9582 · steps=8/8]
  PASS  改 url → pack_id 必须变  [cee30306021d9582 vs a04b94093f9cad47]
  PASS  改 seed → pack_id 必须变  [cee30306021d9582 vs 2bf2799646d37226]
  PASS  改 动作序列 → pack_id 必须变  [cee30306021d9582 vs 43707946f9c530d6]
  PASS  改 缺陷签名 → pack_id 必须变  [cee30306021d9582 vs e0f42f11993e760b]
  PASS  改录制时间戳 → pack_id 不变（身份不随墙钟漂移）  [cee30306021d9582]
== 6. 正对照：把间隙上限收到可跳距离以内，工具必须保持沉默 ==
  PASS  可通关变体上零误报  [0/5 误报]
== 7. 随机策略基线（对照表里的下限） ==
  PASS  随机基线能跑完  [steps=5 states=5 defect=unwinnable]
== 8. 策略层：语义启发式 + LLM 不可用时必须如实标注降级 ==
  PASS  语义策略能跑完  [steps=4 defect=unwinnable]
  PASS  LLM 策略在无端点时不崩
  PASS  LLM 不可用被如实记进 trace  [LLM 全程不可用，本列实际等价于 curiosity]
  PASS  LLM 臂仍产出可用结果（等价 curiosity）
     降级原因: 缺少配置: base_url,api_key
== 8b. LLM 记账：整局计数与三态降级由数出来的字段说话 ==
  PASS  合法命中：degradation=none、hits 与 decision_count 等于整局步数、零回退  [{"degradation": "none", "llm_hits": 5, "llm_misses": 0, "fallbacks": 0, "decision_count": 5}]
  PASS  非法动作：degradation=invalid_action、misses 与回退都计满、非法动作没被执行  [{"degradation": "invalid_action", "llm_hits": 0, "llm_misses": 4, "fallbacks": 4, "decision_count": 4}]
  PASS  端点不在：degradation=endpoint_unavailable、零调用、整局都算回退  [{"degradation": "endpoint_unavailable", "llm_hits": 0, "llm_misses": 0, "fallbacks": 3, "decision_count": 3, "calls": {"calls": 0, "failures": 0}}]
  PASS  预算用完：前 2 步算命中、后 3 步计入 cap_skipped、降级为 decision_cap  [{"degradation": "decision_cap", "llm_hits": 2, "llm_misses": 0, "fallbacks": 3, "decision_count": 5, "cap_skipped": 3}]
== 9. 渲染后端自证：软件渲染必须报警，且仪器不许改动被测游戏 ==
  PASS  探针报得出渲染后端  [{"webgl": true, "renderer": "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)), SwiftShader driver)", "vendor": "Google Inc. (Go]
  PASS  环境量已归集成报警句
  PASS  本机是软件渲染 ⇒ 必须正在报警  [🔴 软件渲染（`ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)),]
  PASS  重复读渲染后端不改变状态哈希  [sha256:99e42 vs sha256:99e42 · renderer=ANGLE (Google, Vulkan 1.3.0 (SwiftShader]
  PASS  渲染后端读数跨调用一致（环境量该有的样子）
  PASS  植入 SwiftShader ⇒ 分类器开火  [🔴 软件渲染（`ANGLE (Google, Vulkan 0.0.0 (SwiftShader, llvmpipe)`]
  PASS  真 GPU ⇒ 分类器沉默
  PASS  掩码串 ⇒ 降档而不是沉默  [⚠️ 只拿到掩码后的 renderer 串 ⇒ 是否软件渲染判不准，强度降一档]
  PASS  空读数不许编出一句报警

M0 全部通过
```

## task-4-green-m10-attempt1.log

```text
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m10_analyze.py", line 996, in <module>
    fn()
    ~~^^
  File "D:\AI游戏比赛\repo-upload-safety\tests\m10_analyze.py", line 75, in test_parse_valid
    assert accepted.code_ref == "js/game_manager.js:9-9"
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError
```

## task-4-green-m10.log

```text
D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:720: UserWarning: The parameters have been moved from the Blocks constructor to the launch() method in Gradio 6.0: head. Please pass these parameters to launch() instead.
  with gr.Blocks(title="PlayTest · AI 试玩员", head=_MOBILE_HEAD, delete_cache=(300, 1800)) as demo:
D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:720: UserWarning: The parameters have been moved from the Blocks constructor to the launch() method in Gradio 6.0: head. Please pass these parameters to launch() instead.
  with gr.Blocks(title="PlayTest · AI 试玩员", head=_MOBILE_HEAD, delete_cache=(300, 1800)) as demo:
PASS test_parse_valid
PASS test_dataclass_defaults_preserve_positional_compatibility
PASS test_reject_wrong_source_excerpt
PASS test_reject_source_outside_context
PASS test_reject_behavior_without_trace
PASS test_reject_legacy_free_text_code_ref
PASS test_reject_non_dict_suggestion
PASS test_accept_behavior_evidence_from_episode_trace
PASS test_mixed_suggestions_balance_and_render_only_verified_evidence
PASS test_report_indents_untrusted_source_evidence_as_code
PASS test_degraded_when_unavailable
PASS test_degraded_on_complete_none
PASS test_report_md_labels_advice
PASS test_report_md_honest_negative
PASS test_analyze_requests_large_token_budget
PASS test_bundled_2048_self_contained
PASS test_bundled_2048_embeds_mit_license
PASS test_read_sources_covers_core_logic
PASS test_degraded_wording_matches_cause
PASS test_upload_no_input
PASS test_upload_bad_url_scheme
PASS test_upload_zip_slip_rejected
PASS test_upload_ssrf_loopback_rejected
PASS test_upload_ssrf_private_rejected
PASS test_upload_zip_bomb_rejected
PASS test_upload_staging_removed_after_report
PASS test_upload_rejects_invalid_zip_with_clear_message
PASS test_upload_uses_isolated_runner_for_file_analysis
PASS test_upload_rejects_credentials_without_a_request
PASS test_upload_url_direct_response_preserves_game_bytes
PASS test_upload_zip_preserves_relative_assets
PASS test_upload_post_mortem_keeps_sandbox
PASS test_upload_rejects_uncommon_zip_compression
PASS test_zip_unpack_timeout_cleans_staging
PASS test_incomplete_trial_does_not_claim_no_crash
PASS test_upload_reports_missing_local_asset
PASS test_gradio_creator_file_accepts_only_registered_uploads
NOT_RUN test_linux_upload_worker_denies_ip_sockets requires Linux
PASS test_browser_probe_survives_unreadable_paths
PASS test_browser_probe_finds_playwright_browsers_path
NOT_RUN test_upload_trial_reaps_chromium_workers requires Linux
PASS test_upload_worker_timeout_kills_descendants
PASS test_windows_upload_worker_cleans_descendants_when_worker_exits
NOT_RUN test_linux_upload_worker_subreaper_failure_aborts requires Linux
NOT_RUN test_linux_upload_worker_filter_failure_aborts requires Linux
PASS test_download_guard_rejects_gradio_slash_file_route
PASS test_replay_rejects_urls_outside_bundled_games
PASS test_replay_total_deadline_stops_remaining_actions
PASS test_replay_pack_limits_reject_resource_exhaustion
PASS test_gradio_cache_expiry_and_shutdown_delete_uploads
m10_analyze: PASS
```

## task-4-green-m11.log

```text
PASS test_source_exact_single_line_and_multiline_ranges
PASS test_source_rejects_wrong_or_empty_excerpt
PASS test_source_rejects_paths_outside_model_context
PASS test_source_rejects_bad_ranges_and_non_integer_bounds
PASS test_missing_and_unknown_evidence_types
PASS test_behavior_accepts_single_step_and_changed_interval
PASS test_behavior_rejects_relation_mismatch
PASS test_behavior_rejects_bad_ranges_and_non_integer_steps
PASS test_behavior_requires_nonempty_trace_list
PASS test_behavior_rejects_broken_hashes_and_step_indices
PASS test_numbered_sources_uses_core_priority_and_exact_line_numbers
PASS test_budget_only_exposes_displayed_files_and_complete_lines
PASS test_budget_preserves_displayed_trailing_blank_line
PASS test_budget_keeps_whole_later_blocks_when_they_fit
PASS test_source_files_reads_only_supported_files_with_forward_slash_keys
PASS test_analyze_prompt_receives_numbered_sources
m11_evidence: PASS
```

## task-4-green-m2.log

```text
== 0. 先拿到一个真实开火的复现包 ==
  PASS  基线开火
      unwinnable unwinnable@fa610641321a|terminals=2|horizon=12
== 1. 锚点纪律：0 次与 2 次都必须炸 ==
  PASS  源文件被复制而非原地改  [['index.html']]
  PASS  锚点 0 次 被拒  [锚点出现 0 次，要求恰好 1 次：index.html :: '这一行在本文件里不存在']
  PASS  锚点 2 次 被拒  [锚点出现 3 次，要求恰好 1 次：index.html :: 'G.platforms[G.idx + 1]']
  PASS  空操作 被拒  [补丁是空操作（old == new），这类'修复'永远不会改变判据]
== 2. 真补丁：缺陷消失 ==
  PASS  修复闭环 ok  [缺陷判据不再开火; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
     回归: {"seeds": 5, "defects": {}, "errors": 0}
  PASS  其余种子无新缺陷  [{}]
  PASS  报告里标明补丁来自人工
== 3. 负控：改无关行时缺陷必须还在 ==
  PASS  无关改动没有把它判绿  [缺陷仍存在：unwinnable; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
  PASS  负控后缺陷仍在原位  [{'kind': 'unwinnable', 'first_seen_step': 88, 'signature': 'unwinnable@fa610641321a|terminals=2|horizon=12', 'detail': {'state': {'cooldown': 0, 'dead': False, 'hp': 1, 'level': 1, 'maxGap': 6, 'nextGap': 4, 'reach': 3, 'score': 13, 'total': 11, 'won': False}, 'horizon': 12, 'terminals_reachable': [{'hash': 'sha256:7c1e50031f9df3fd9c31b4baa868bde16b3c4bc2505b9baee62b1d6065e8068d', 'win': False, 'depth': 1, 'action': 'jump'}, {'hash': 'sha256:7c1e50031f9df3fd9c31b4baa868bde16b3c4bc2505b9baee62b1d6065e8068d', 'win': False, 'depth': 2, 'action': 'jump'}], 'note': '可达终局全部为失败结局：该局面已不可能通关'}}]
== 4. LLM 生成器在无端点时如实返回 None，不编造补丁 ==
  PASS  无端点时不产出补丁  [缺少配置: base_url,api_key]
== 5. 「修好了」这个词的三条腿：回归必须进布尔值，不能只进备注 ==
  PASS  植入回归 ⇒ 判红（旧代码这里会判绿）  [["引入回归：其余种子出现新缺陷 {'crash': 2}"]]
  PASS  判红要说清是哪条腿  [["引入回归：其余种子出现新缺陷 {'crash': 2}"]]
  PASS  其余种子跑炸也不算修好  [["其余种子有 3 局跑炸 —— 崩溃不是'修好了'的一部分"]]
  PASS  缺陷仍在原位 ⇒ 判红
  PASS  三条腿都过 ⇒ 判绿（正向对照，防我把判据写死成恒红）  [['缺陷判据不再开火']]
  PASS  真夹具那一次仍然判绿（说明新布尔没被写死成恒红）  [缺陷判据不再开火; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
  PASS  真夹具的回归读数干净  [{"seeds": 5, "defects": {}, "errors": 0}]
== 6. 复现包 ingestion 结构校验：坏包干净拒绝，真实合法包仍接受 ==
  PASS  缺 game 键被干净拒绝  [缺 game 对象（或类型错）]
  PASS  缺 initial_state.seed 被干净拒绝  [缺 initial_state.seed（整数）]
  PASS  缺 initial_state.hash 被干净拒绝  [缺 initial_state.hash（非空字符串）]
  PASS  缺 actions 被干净拒绝  [缺 actions（非空动作序列）]
  PASS  缺 defect.signature 被干净拒绝  [缺 defect.signature（非空字符串）]
  PASS  game 类型错（非 dict）被干净拒绝  [缺 game 对象（或类型错）]
  PASS  actions 类型错（非 list）被干净拒绝  [缺 actions（非空动作序列）]
  PASS  空 actions 被干净拒绝  [缺 actions（非空动作序列）]
  PASS  seed 类型错（非 int）被干净拒绝  [缺 initial_state.seed（整数）]
  PASS  action 项缺 hash_after 被干净拒绝  [actions[0].hash_after 必须是字符串]
  PASS  真实合法包仍被接受（正对照，防恒红把合法包也拒了）
== 6b. UI ingestion（do_replay/do_fix）同样干净拒绝，不在坏包上开浏览器 ==
  PASS  do_replay 缺 game 干净拒绝（不 KeyError 崩）  [复现包结构不完整：`缺 game 对象（或类型错）`]
  PASS  do_fix 缺 game 干净拒绝（不裸崩）  [复现包结构不完整：`缺 game 对象（或类型错）`]
== 6c. replay_repeat ingestion 同样干净拒绝坏包（堵 tools/replay_repeat.py:97 裸 json.loads 旁路） ==
输入快照 dummy.har：15 B / sha256=0ef36482f5ea57d9…
  PASS  replay_repeat 坏包干净拒绝（不 KeyError 裸崩）  [缺 initial_state 对象（或类型错）]
输入快照 dummy.har：15 B / sha256=0ef36482f5ea57d9…
  cee30306021d9582 第 1 遍 rc=0 1/1 hashes_match=True

已写 D:\AI游戏比赛\repo-upload-safety\out\fix-work\schema\replay_repeat\repeat.json：1 枚包 × 1 遍；不一致 0 枚
  PASS  replay_repeat 好包仍被接受（正对照，防恒红）  [rc=0]

M2 修复闭环全部通过
```

## task-4-red-m10.log

```text
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m10_analyze.py", line 996, in <module>
    fn()
    ~~^^
  File "D:\AI游戏比赛\repo-upload-safety\tests\m10_analyze.py", line 73, in test_parse_valid
    assert len(r.suggestions) == 1 and not r.degraded
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError
```

## task-4-red-m11.log

```text
PASS test_source_exact_single_line_and_multiline_ranges
PASS test_source_rejects_wrong_or_empty_excerpt
PASS test_source_rejects_paths_outside_model_context
PASS test_source_rejects_bad_ranges_and_non_integer_bounds
PASS test_missing_and_unknown_evidence_types
PASS test_behavior_accepts_single_step_and_changed_interval
PASS test_behavior_rejects_relation_mismatch
PASS test_behavior_rejects_bad_ranges_and_non_integer_steps
PASS test_behavior_requires_nonempty_trace_list
PASS test_behavior_rejects_broken_hashes_and_step_indices
PASS test_numbered_sources_uses_core_priority_and_exact_line_numbers
PASS test_budget_only_exposes_displayed_files_and_complete_lines
PASS test_budget_preserves_displayed_trailing_blank_line
PASS test_budget_keeps_whole_later_blocks_when_they_fit
PASS test_source_files_reads_only_supported_files_with_forward_slash_keys
PASS test_analyze_prompt_receives_numbered_sources
m11_evidence: PASS
```

## task-4-report-audit-attempt1.log

```text
Traceback (most recent call last):
  File "<stdin>", line 16, in <module>
AssertionError: embedded diff mismatch: task-4-analyze.diff
```

## task-4-report-audit.log

```text
PASS embedded diff exact task-4-analyze.diff
PASS embedded diff exact task-4-m10.diff
PASS recorded RC matrix 12
PASS source hashes 4
TASK4_REPORT_AUDIT_PASS
```

## task-4-analyze.diff.rc

```text
1
```

## task-4-byte-whitespace.rc

```text
0
```

## task-4-context-negative.rc

```text
0
```

## task-4-diff-check.rc

```text
0
```

## task-4-green-m0.rc

```text
0
```

## task-4-green-m10-attempt1.rc

```text
1
```

## task-4-green-m10.rc

```text
0
```

## task-4-green-m11.rc

```text
0
```

## task-4-green-m2.rc

```text
0
```

## task-4-m10.diff.rc

```text
1
```

## task-4-red-m10.rc

```text
1
```

## task-4-red-m11.rc

```text
0
```

## task-4-report-audit-attempt1.rc

```text
1
```

## task-4-report-audit.rc

```text
0
```
