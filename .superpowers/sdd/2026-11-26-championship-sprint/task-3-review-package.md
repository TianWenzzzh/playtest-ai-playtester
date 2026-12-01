# Task 3 独立评审包（P1 修复后）
## 范围与基线
- 任务：Task 3 结构化证据校验器；本包是首轮评审后的完整更新包。
- 基线：HEAD `157941ec35d525adea1d2d53ce5e4485492567e2` + 已验收 Task 1/2 未提交候选；仅含 Task 3 增量。
- analyze.py 的 before 是任务开始前快照，不混入 Task 1 的 trial_completed 变更。
- 未 commit/push/deploy/publish；未读取凭据。
## 当前文件 SHA-256
- `playtest/analyze.py`: `f995c86b4c482532e81b79dc8cb09b97201bf9d597322fa21d9c86a6fb74971d`- before: `873d843c3e4baffbc276ab44f24842017c672de714cd7ac45417990d976f4278`- `playtest/evidence.py`: `966fb6e64a7f04b698db654453039c35cf16cda4f87ed818d45639ec4d7d4d3d`- `tests/m11_evidence.py`: `d73295f93aeada9733987b84fb7c1fa6c16c8fb59a7114617f709f3df9ea27df`
## Task 3 完整增量 diff
### playtest/analyze.py

```diff
--- a/playtest/analyze.py
+++ b/playtest/analyze.py
@@ -12,6 +12,7 @@
 from pathlib import Path
 from typing import Any
 
+from .evidence import numbered_sources, source_files
 from .llm import LLMClient, parse_json_object
 
 CATEGORIES = ("玩法", "平衡", "UX", "代码")
@@ -38,26 +39,8 @@
 
 
 def _read_sources(game_dir: Path, limit: int = 22000) -> str:
-    # 优先核心游戏逻辑（玩法/平衡/输入/渲染），polyfill 与 HTML/CSS 排后，
-    # 避免截断预算被兼容代码吃掉、读不到真正的游戏机制。
-    # 22000 覆盖 2048 全部核心 js（实测合计 ≈20746 含头/分隔），输入/存储/瓦片不再被切。
-    core = ("game_manager", "grid", "tile", "html_actuator", "keyboard_input_manager",
-            "local_storage_manager", "application")
-
-    def prio(p: Path) -> tuple:
-        name = p.stem
-        if p.suffix == ".js" and any(c in name for c in core):
-            return (0, name)
-        if p.suffix == ".js" and "polyfill" in name:
-            return (3, name)
-        if p.suffix == ".js":
-            return (1, name)
-        return (2, name)
-
-    files = [p for p in game_dir.rglob("*")
-             if p.is_file() and p.suffix in (".html", ".js", ".css")]
-    parts = [f"// {p.relative_to(game_dir)}\n" + p.read_text(encoding="utf-8", errors="replace")
-             for p in sorted(files, key=prio)]
+    # 兼容既有调用方与测试：保留未编号的原文视图；分析 prompt 使用带行号上下文。
+    parts = [f"// {path}\n{content}" for path, content in source_files(game_dir).items()]
     return "\n\n".join(parts)[:limit]
 
 
@@ -87,7 +70,7 @@
                               unconfigured=True)
     obs = {"stats": stats, "defect": detected[0] if detected else None,
            "render_note": getattr(episode, "render_note", "") if episode else ""}
-    raw = client.complete(_prompt(_read_sources(game_dir), obs), force_json=True, max_tokens=2000)
+    raw = client.complete(_prompt(numbered_sources(source_files(game_dir)), obs), force_json=True, max_tokens=2000)
     data = parse_json_object(raw)
     if data is None:
         # 端点可用但调用失败（超时/HTTPError）或返回无法解析 ⇒ 降级标注，不静默空报告伪装实跑。
```
### playtest/evidence.py

```diff
--- /dev/null
+++ b/playtest/evidence.py
@@ -0,0 +1,155 @@
+"""源码上下文组织与纯结构化证据核验，不判断建议的主观正确性。"""
+from __future__ import annotations
+
+from dataclasses import dataclass
+from pathlib import Path, PurePosixPath
+from typing import Any
+
+
+@dataclass(frozen=True)
+class EvidenceValidation:
+    valid: bool
+    display: str = ""
+    reason: str = ""
+
+
+def _source_priority(path: str) -> tuple[int, str]:
+    p = PurePosixPath(path)
+    name = p.stem
+    core = ("game_manager", "grid", "tile", "html_actuator", "keyboard_input_manager",
+            "local_storage_manager", "application")
+    if p.suffix == ".js" and any(c in name for c in core):
+        return (0, path)
+    if p.suffix == ".js" and "polyfill" in name:
+        return (3, path)
+    if p.suffix == ".js":
+        return (1, path)
+    return (2, path)
+
+
+def source_files(game_dir: Path) -> dict[str, str]:
+    """按既有核心文件优先级读取 HTML / JS / CSS，键统一使用正斜杠。"""
+    files = [p for p in game_dir.rglob("*")
+             if p.is_file() and p.suffix in (".html", ".js", ".css")]
+    return {p.relative_to(game_dir).as_posix(): p.read_text(encoding="utf-8", errors="replace")
+            for p in sorted(files, key=lambda p: _source_priority(p.relative_to(game_dir).as_posix()))}
+
+
+def _numbered_sources_with_context(sources: dict[str, str], limit: int = 22000
+                                   ) -> tuple[str, dict[str, str]]:
+    """返回预算内的带行号文本，以及文本中实际显示的源码子集。
+
+    只纳入完整显示的文件块或完整显示的行前缀；部分显示的文件在映射中也只保留
+    已显示行，后续未显示文件不进入映射，避免核验器接受模型没看到的源码。
+    """
+    if limit <= 0:
+        return "", {}
+    blocks: list[str] = []
+    context: dict[str, str] = {}
+    used = 0
+    for path in sorted(sources, key=_source_priority):
+        content = sources[path]
+        lines = content.splitlines()
+        if not lines:
+            continue
+        header = f"--- {path} ---"
+        numbered = [f"{i}: {line}" for i, line in enumerate(lines, 1)]
+        separator = "\n\n" if blocks else ""
+        block = header + "\n" + "\n".join(numbered)
+        if used + len(separator) + len(block) <= limit:
+            blocks.append(block)
+            context[path] = content
+            used += len(separator) + len(block)
+            continue
+
+        remaining = limit - used - len(separator)
+        shown: list[str] = []
+        for line in numbered:
+            addition = len(line) + (1 if shown else len(header) + 1)
+            if addition > remaining:
+                break
+            shown.append(line)
+            remaining -= addition
+        if shown:
+            blocks.append(header + "\n" + "\n".join(shown))
+            context[path] = "\n".join(lines[:len(shown)])
+            if lines[len(shown) - 1] == "":
+                context[path] += "\n"
+        break
+    return "\n\n".join(blocks), context
+
+
+def numbered_sources(sources: dict[str, str], limit: int = 22000) -> str:
+    return _numbered_sources_with_context(sources, limit)[0]
+
+
+def _invalid(reason: str) -> EvidenceValidation:
+    return EvidenceValidation(False, reason=reason)
+
+
+def _integer(value: Any) -> bool:
+    return isinstance(value, int) and not isinstance(value, bool)
+
+
+def _validate_source(ref: dict[str, Any], sources: dict[str, str]) -> EvidenceValidation:
+    path = ref.get("path")
+    if (not isinstance(path, str) or path not in sources or path.startswith("/")
+            or "\\" in path or ".." in PurePosixPath(path).parts):
+        return _invalid("source_not_in_context")
+    start, end = ref.get("line_start"), ref.get("line_end")
+    lines = sources[path].splitlines()
+    if (not _integer(start) or not _integer(end)
+            or not 1 <= start <= end <= len(lines)):
+        return _invalid("source_bad_range")
+    excerpt = ref.get("excerpt")
+    if excerpt != "\n".join(lines[start - 1:end]):
+        return _invalid("source_excerpt_mismatch")
+    return EvidenceValidation(True, f"{path}:{start}-{end}\n{excerpt}")
+
+
+def _validate_behavior(ref: dict[str, Any], action_trace: list[dict[str, Any]]) -> EvidenceValidation:
+    if not isinstance(action_trace, list) or not action_trace:
+        return _invalid("behavior_trace_unavailable")
+    start, end = ref.get("start_step"), ref.get("end_step")
+    if (not _integer(start) or not _integer(end)
+            or not 1 <= start <= end <= len(action_trace)):
+        return _invalid("behavior_bad_range")
+    relation = ref.get("relation")
+    if relation is None or relation == "":
+        return _invalid("missing_evidence")
+    if relation not in ("unchanged", "changed"):
+        return _invalid("unknown_type")
+
+    rows = action_trace[start - 1:end]
+    for offset, row in enumerate(rows):
+        expected_i = start - 1 + offset
+        if (not isinstance(row, dict) or not _integer(row.get("i"))
+                or row["i"] != expected_i
+                or not isinstance(row.get("hash_before"), str)
+                or not isinstance(row.get("hash_after"), str)):
+            return _invalid("behavior_discontinuous")
+        if offset and row["hash_before"] != rows[offset - 1]["hash_after"]:
+            return _invalid("behavior_discontinuous")
+
+    changed = any(row["hash_before"] != row["hash_after"] for row in rows)
+    if (relation == "unchanged" and changed) or (relation == "changed" and not changed):
+        return _invalid("behavior_relation_mismatch")
+    actions = " -> ".join(str(row.get("action", "")) for row in rows)
+    display = (f"steps {start}-{end} ({relation}): {actions}; "
+               f"{rows[0]['hash_before']} -> {rows[-1]['hash_after']}")
+    return EvidenceValidation(True, display)
+
+
+def validate_evidence(ref: Any, sources: dict[str, str],
+                      action_trace: list[dict[str, Any]]) -> EvidenceValidation:
+    """核验模型引用是否指向真实可见源码或真实连续动作轨迹。"""
+    if not isinstance(ref, dict) or not ref:
+        return _invalid("missing_evidence")
+    kind = ref.get("type")
+    if kind is None or kind == "":
+        return _invalid("missing_evidence")
+    if kind == "source":
+        return _validate_source(ref, sources)
+    if kind == "behavior":
+        return _validate_behavior(ref, action_trace)
+    return _invalid("unknown_type")
```
### tests/m11_evidence.py

```diff
--- /dev/null
+++ b/tests/m11_evidence.py
@@ -0,0 +1,236 @@
+"""m11 · 结构化证据核验：合法正对照、错误引用负对照、上下文预算同源。"""
+import pathlib
+import sys
+import tempfile
+
+sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
+
+from playtest.evidence import (
+    _numbered_sources_with_context,
+    numbered_sources,
+    source_files,
+    validate_evidence,
+)
+
+SOURCES = {
+    "index.html": "<main>\n<button>Start</button>\n</main>\n",
+    "game.js": "const state = {};\nfunction start() { state.running = true; }\n",
+}
+TRACE = [
+    {"i": 0, "action": "click:button:Start", "hash_before": "sha256:a", "hash_after": "sha256:b"},
+    {"i": 1, "action": "wait", "hash_before": "sha256:b", "hash_after": "sha256:b"},
+    {"i": 2, "action": "ArrowRight", "hash_before": "sha256:b", "hash_after": "sha256:c"},
+]
+REASONS = {
+    "missing_evidence", "unknown_type", "source_not_in_context", "source_bad_range",
+    "source_excerpt_mismatch", "behavior_trace_unavailable", "behavior_bad_range",
+    "behavior_discontinuous", "behavior_relation_mismatch",
+}
+
+
+def source(start=2, end=2, excerpt="function start() { state.running = true; }", path="game.js"):
+    return {"type": "source", "path": path, "line_start": start, "line_end": end, "excerpt": excerpt}
+
+
+def behavior(start=2, end=2, relation="unchanged"):
+    return {"type": "behavior", "start_step": start, "end_step": end, "relation": relation}
+
+
+def expect_invalid(ref, reason, *, sources=SOURCES, trace=TRACE):
+    result = validate_evidence(ref, sources, trace)
+    assert not result.valid, f"错误引用被接受: {ref!r}"
+    assert result.reason == reason, (ref, result)
+    assert result.reason in REASONS and result.display == "", result
+
+
+def test_source_exact_single_line_and_multiline_ranges():
+    single = validate_evidence(source(), SOURCES, TRACE)
+    assert single.valid and single.reason == ""
+    assert "game.js" in single.display and "2-2" in single.display
+    assert "function start() { state.running = true; }" in single.display
+
+    multi = validate_evidence(source(1, 2, "const state = {};\nfunction start() { state.running = true; }"),
+                              SOURCES, TRACE)
+    assert multi.valid and "1-2" in multi.display
+
+    spaced_sources = {"game.js": "  first\n\nthird  \n"}
+    spaced = validate_evidence(source(1, 3, "  first\n\nthird  ", path="game.js"),
+                               spaced_sources, TRACE)
+    assert spaced.valid, "空行与行首尾空格也是源码的一部分"
+    expect_invalid(source(1, 3, "  first\n\nthird  \n"), "source_excerpt_mismatch",
+                   sources=spaced_sources)
+
+
+def test_source_rejects_wrong_or_empty_excerpt():
+    expect_invalid(source(excerpt="function start() { state.running = false; }"),
+                   "source_excerpt_mismatch")
+    expect_invalid(source(excerpt=""), "source_excerpt_mismatch")
+    expect_invalid(source(excerpt=None), "source_excerpt_mismatch")
+
+
+def test_source_rejects_paths_outside_model_context():
+    expect_invalid(source(path="../game.js"), "source_not_in_context")
+    expect_invalid(source(path="missing.js"), "source_not_in_context")
+    expect_invalid(source(path="/game.js"), "source_not_in_context")
+    expect_invalid(source(path="js\\game.js"), "source_not_in_context")
+    expect_invalid(source(path=2), "source_not_in_context")
+
+
+def test_source_rejects_bad_ranges_and_non_integer_bounds():
+    for start, end in [(0, 2), (2, 0), (2, 99), (3, 2), (True, 2), (1, False),
+                       (1.0, 2), (1, "2"), (None, 2)]:
+        expect_invalid(source(start, end), "source_bad_range")
+    expect_invalid({"type": "source", "path": "game.js", "line_start": 1,
+                    "excerpt": "const state = {};"}, "source_bad_range")
+
+
+def test_missing_and_unknown_evidence_types():
+    for ref in [None, [], "", {}, {"path": "game.js"}, {"type": None}, {"type": "source"}]:
+        reason = "source_not_in_context" if ref == {"type": "source"} else "missing_evidence"
+        expect_invalid(ref, reason)
+    expect_invalid({"type": "grounding"}, "unknown_type")
+    expect_invalid(behavior(relation="sometimes"), "unknown_type")
+    expect_invalid({"type": "behavior", "start_step": 1, "end_step": 1}, "missing_evidence")
+
+
+def test_behavior_accepts_single_step_and_changed_interval():
+    single = validate_evidence(behavior(2, 2, "unchanged"), SOURCES, TRACE)
+    assert single.valid and single.reason == ""
+    assert "2-2" in single.display and "unchanged" in single.display
+    assert "wait" in single.display and "sha256:b" in single.display
+
+    changed = validate_evidence(behavior(1, 3, "changed"), SOURCES, TRACE)
+    assert changed.valid, changed
+    assert "1-3" in changed.display and "changed" in changed.display
+    assert "click:button:Start" in changed.display and "ArrowRight" in changed.display
+    assert "sha256:a" in changed.display and "sha256:c" in changed.display
+
+
+def test_behavior_rejects_relation_mismatch():
+    expect_invalid(behavior(1, 3, "unchanged"), "behavior_relation_mismatch")
+    expect_invalid(behavior(2, 2, "changed"), "behavior_relation_mismatch")
+
+
+def test_behavior_rejects_bad_ranges_and_non_integer_steps():
+    for start, end in [(0, 2), (2, 0), (1, 4), (4, 4), (3, 2), (True, 2),
+                       (1, False), (1.0, 2), (1, "2"), (None, 2)]:
+        expect_invalid(behavior(start, end), "behavior_bad_range")
+
+
+def test_behavior_requires_nonempty_trace_list():
+    for trace in [None, [], (), {}, "trace"]:
+        expect_invalid(behavior(), "behavior_trace_unavailable", trace=trace)
+
+
+def test_behavior_rejects_broken_hashes_and_step_indices():
+    broken = [dict(row) for row in TRACE]
+    broken[1]["hash_before"] = "sha256:broken"
+    expect_invalid(behavior(1, 3), "behavior_discontinuous", trace=broken)
+
+    for field, value in [("i", 2), ("i", True), ("hash_before", None), ("hash_after", 7)]:
+        malformed = [dict(row) for row in TRACE]
+        malformed[1][field] = value
+        expect_invalid(behavior(1, 3), "behavior_discontinuous", trace=malformed)
+    malformed = [dict(row) for row in TRACE]
+    malformed[1] = None
+    expect_invalid(behavior(1, 3), "behavior_discontinuous", trace=malformed)
+
+
+def test_numbered_sources_uses_core_priority_and_exact_line_numbers():
+    text = numbered_sources(SOURCES)
+    assert text == (
+        "--- game.js ---\n"
+        "1: const state = {};\n"
+        "2: function start() { state.running = true; }\n\n"
+        "--- index.html ---\n"
+        "1: <main>\n"
+        "2: <button>Start</button>\n"
+        "3: </main>"
+    )
+    text = numbered_sources({"polyfill.js": "old\n", "game.js": "logic\n",
+                             "style.css": "body {}\n", "index.html": "<main>\n",
+                             "js/game_manager.js": "manager\n"})
+    headers = [line for line in text.splitlines() if line.startswith("---")]
+    assert headers == ["--- js/game_manager.js ---", "--- game.js ---",
+                       "--- index.html ---", "--- style.css ---", "--- polyfill.js ---"]
+
+
+def test_budget_only_exposes_displayed_files_and_complete_lines():
+    sources = {"game_manager.js": "one\ntwo\nthree\n", "later.js": "secret\n"}
+    first_line = "--- game_manager.js ---\n1: one"
+    text, context = _numbered_sources_with_context(sources, limit=len(first_line))
+    assert text == first_line
+    assert context == {"game_manager.js": "one"}
+    assert validate_evidence(source(1, 1, "one", path="game_manager.js"), context, TRACE).valid
+    expect_invalid(source(2, 2, "two", path="game_manager.js"), "source_bad_range", sources=context)
+    expect_invalid(source(1, 1, "secret", path="later.js"), "source_not_in_context", sources=context)
+
+    text, context = _numbered_sources_with_context(sources, limit=len("--- game_manager.js ---"))
+    assert text == "" and context == {}, "不能暴露一个没有显示任何源码行的文件头"
+    assert numbered_sources(sources, limit=0) == ""
+
+
+def test_budget_preserves_displayed_trailing_blank_line():
+    sources = {"game_manager.js": "first\n\nsecret\n", "later.js": "hidden\n"}
+    prefix = "--- game_manager.js ---\n1: first\n2: "
+    text, context = _numbered_sources_with_context(sources, limit=len(prefix))
+    assert text == prefix
+    visible = validate_evidence(source(2, 2, "", path="game_manager.js"), context, TRACE)
+    assert visible.valid, visible
+    assert context == {"game_manager.js": "first\n\n"}
+    expect_invalid(source(3, 3, "secret", path="game_manager.js"),
+                   "source_bad_range", sources=context)
+    expect_invalid(source(1, 1, "hidden", path="later.js"),
+                   "source_not_in_context", sources=context)
+
+
+def test_budget_keeps_whole_later_blocks_when_they_fit():
+    sources = {"game.js": "logic\n", "index.html": "<main>\n</main>\n"}
+    text, context = _numbered_sources_with_context(sources, limit=1000)
+    assert context == sources
+    assert text == numbered_sources(sources, limit=1000)
+
+
+def test_source_files_reads_only_supported_files_with_forward_slash_keys():
+    with tempfile.TemporaryDirectory() as td:
+        root = pathlib.Path(td)
+        (root / "js").mkdir()
+        (root / "js" / "game_manager.js").write_text("manager\n", encoding="utf-8")
+        (root / "index.html").write_text("<main>\n", encoding="utf-8")
+        (root / "style.css").write_text("body {}\n", encoding="utf-8")
+        (root / "ignored.txt").write_text("secret\n", encoding="utf-8")
+        files = source_files(root)
+        assert files == {"js/game_manager.js": "manager\n", "index.html": "<main>\n",
+                         "style.css": "body {}\n"}
+        assert list(files) == ["js/game_manager.js", "index.html", "style.css"]
+
+
+def test_analyze_prompt_receives_numbered_sources_without_report_wiring():
+    from playtest.analyze import analyze_game
+
+    class FakeClient:
+        cfg = type("C", (), {"available": lambda self: True})()
+
+        def __init__(self):
+            self.messages = None
+
+        def complete(self, messages, **kwargs):
+            self.messages = messages
+            return '{"summary":"x","suggestions":[]}'
+
+    with tempfile.TemporaryDirectory() as td:
+        root = pathlib.Path(td)
+        (root / "game.js").write_text("const state = {};\n", encoding="utf-8")
+        client = FakeClient()
+        report = analyze_game(root, None, client)
+        assert not report.degraded and report.suggestions == []
+        prompt = client.messages[1]["content"]
+        assert "--- game.js ---\n1: const state = {};" in prompt
+
+
+if __name__ == "__main__":
+    for name, fn in list(globals().items()):
+        if name.startswith("test_"):
+            fn()
+            print("PASS", name)
+    print("m11_evidence: PASS")
```

## task-3-brief.md
### Task 3: Implement Structured Evidence Validation

**Files:**
- Create: `playtest/evidence.py`
- Create: `tests/m11_evidence.py`
- Modify: `playtest/analyze.py:40-71`

**Interfaces:**
- `source_files(game_dir: pathlib.Path) -> dict[str, str]`
- `numbered_sources(sources: dict[str, str], limit: int = 22000) -> str`
- `EvidenceValidation(valid: bool, display: str, reason: str)`
- `validate_evidence(ref: Any, sources: dict[str, str], action_trace: list[dict[str, Any]]) -> EvidenceValidation`
- Stable reason codes: `missing_evidence`, `unknown_type`, `source_not_in_context`, `source_bad_range`, `source_excerpt_mismatch`, `behavior_trace_unavailable`, `behavior_bad_range`, `behavior_discontinuous`, `behavior_relation_mismatch`.

- [ ] **Step 1: Write pure positive and negative tests**

Create `tests/m11_evidence.py` using a two-file source mapping and a three-step trace:

```python
SOURCES = {
    "index.html": "<main>\n<button>Start</button>\n</main>\n",
    "game.js": "const state = {};\nfunction start() { state.running = true; }\n",
}
TRACE = [
    {"i": 0, "action": "click:button:Start", "hash_before": "sha256:a", "hash_after": "sha256:b"},
    {"i": 1, "action": "wait", "hash_before": "sha256:b", "hash_after": "sha256:b"},
    {"i": 2, "action": "ArrowRight", "hash_before": "sha256:b", "hash_after": "sha256:c"},
]
```

Assert these exact cases:

```python
assert validate_evidence(
    {"type": "source", "path": "game.js", "line_start": 2, "line_end": 2,
     "excerpt": "function start() { state.running = true; }"},
    SOURCES, TRACE,
).valid

assert not validate_evidence(
    {"type": "source", "path": "game.js", "line_start": 2, "line_end": 2,
     "excerpt": "function start() { state.running = false; }"},
    SOURCES, TRACE,
).valid

assert validate_evidence(
    {"type": "behavior", "start_step": 2, "end_step": 2, "relation": "unchanged"},
    SOURCES, TRACE,
).valid

assert validate_evidence(
    {"type": "behavior", "start_step": 1, "end_step": 3, "relation": "changed"},
    SOURCES, TRACE,
).valid

assert not validate_evidence(
    {"type": "behavior", "start_step": 1, "end_step": 3, "relation": "unchanged"},
    SOURCES, TRACE,
).valid
```

Add negative cases for `../game.js`, line 0, line 99, empty excerpt, step 0, step 4, missing trace, and a trace whose second `hash_before` is `"sha256:broken"`. Every invalid result must have a non-empty stable reason code.

- [ ] **Step 2: Run and verify RED**

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m11_evidence.py
```

Expected: import failure because `playtest.evidence` does not exist.

- [ ] **Step 3: Implement source selection and numbering**

Reuse the existing core-file priority from `_read_sources`. Read only `.html`, `.js`, `.css`; key paths with forward slashes. Build the source map from the same files used for the prompt, so a path outside the model context cannot validate. Number each non-empty source block as:

```text
--- game.js ---
1: const state = {};
2: function start() { state.running = true; }
```

Apply the 22000-character budget to the numbered text. Keep `_read_sources` available for its existing test and compatibility, but have `analyze_game()` use `numbered_sources()`.

- [ ] **Step 4: Implement exact source validation**

Require a dict, `type == "source"`, a string path present in `sources`, integer non-bool `line_start / line_end`, and `1 <= start <= end <= len(lines)`. Compare `excerpt` to `"\n".join(lines[start - 1:end])` exactly. Return a display string containing path, inclusive range, and excerpt.

- [ ] **Step 5: Implement exact behavior validation**

Require a non-empty list of trace rows. Validate integer non-bool 1-based `start_step / end_step` within the trace. Slice the range, require sequential `i` values and `hash_before / hash_after` strings, and require each row after the first to match the previous `hash_after`. For `unchanged`, every row must have equal before / after hashes. For `changed`, at least one row must differ. Return a display string with range, relation, actions, and boundary hashes.

- [ ] **Step 6: Verify GREEN**

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m11_evidence.py
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m10_analyze.py
```

Expected: m11 RC=0; existing analyzer tests still pass before integration changes.

---


## task-3-report.md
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

## task-3-fix-report.md
# Task 3 P1-1 修复报告

## 状态与范围

- **状态：P1-1 已修复，RED/GREEN 与最小探针均取得真实退出码。**
- 仅修改 `playtest/evidence.py` 与 `tests/m11_evidence.py`，并生成本报告及指定的 RED/GREEN 日志、RC 文件。
- 未改 validator、完整文件 context、22000 字符预算或隐藏源码边界；未 commit/push/deploy/publish，未派生子代理，未读取凭据。
- 根因：部分 context 使用 `"\n".join(lines[:len(shown)])`；当最后一个已显示源码行为空字符串时，结果只以一个换行结尾，validator 的 `splitlines()` 会丢弃该已显示空行。

## 精确 diff

```diff
--- a/playtest/evidence.py
+++ b/playtest/evidence.py
@@ -73,6 +73,8 @@
         if shown:
             blocks.append(header + "\n" + "\n".join(shown))
             context[path] = "\n".join(lines[:len(shown)])
+            if lines[len(shown) - 1] == "":
+                context[path] += "\n"
         break
     return "\n\n".join(blocks), context
 
--- a/tests/m11_evidence.py
+++ b/tests/m11_evidence.py
@@ -170,6 +170,20 @@
     assert numbered_sources(sources, limit=0) == ""
 
 
+def test_budget_preserves_displayed_trailing_blank_line():
+    sources = {"game_manager.js": "first\n\nsecret\n", "later.js": "hidden\n"}
+    prefix = "--- game_manager.js ---\n1: first\n2: "
+    text, context = _numbered_sources_with_context(sources, limit=len(prefix))
+    assert text == prefix
+    visible = validate_evidence(source(2, 2, "", path="game_manager.js"), context, TRACE)
+    assert visible.valid, visible
+    assert context == {"game_manager.js": "first\n\n"}
+    expect_invalid(source(3, 3, "secret", path="game_manager.js"),
+                   "source_bad_range", sources=context)
+    expect_invalid(source(1, 1, "hidden", path="later.js"),
+                   "source_not_in_context", sources=context)
+
+
 def test_budget_keeps_whole_later_blocks_when_they_fit():
     sources = {"game.js": "logic\n", "index.html": "<main>\n</main>\n"}
     text, context = _numbered_sources_with_context(sources, limit=1000)
```

修复只在已显示行最后为空时补一个换行，使 context 经 `splitlines()` 后保留原有已显示行数；完整文件仍直接使用原始 `content`。测试同时覆盖可见空行正例、同文件隐藏下一行负例、隐藏文件负例。

## RED 证据

工作目录：`D:\AI游戏比赛\repo-upload-safety`

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m11_evidence.py > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-red.log 2>&1; rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-red.rc; exit "$rc"
```

- **真实 RC=1**。
- 前 12 个既有测试通过；新增测试在 `assert visible.valid, visible` 处失败。
- 失败原文：`AssertionError: EvidenceValidation(valid=False, display='', reason='source_bad_range')`。
- 归因：不是语法错误或夹具错误，而是预算恰好截断在已显示空行后，validator 无法在 context 中找到第 2 行。
- 证据：`.superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-red.log`、`task-3-fix-red.rc`。

## GREEN 证据

### m11

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m11_evidence.py > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m11.log 2>&1; rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m11.rc; exit "$rc"
```

- **真实 RC=0**；16 个测试全部 `PASS`，末行 `m11_evidence: PASS`。
- 新增正例与两个隐藏源码负例均通过。
- 证据：`.superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m11.log`、`task-3-fix-green-m11.rc`。

### m10

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m10_analyze.py > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m10.log 2>&1; rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m10.rc; exit "$rc"
```

- **真实 RC=0**；38 个测试 `PASS`，4 个 Linux 专属测试 `NOT_RUN`，末行 `m10_analyze: PASS`。
- 日志含既有 Gradio 6.0 `UserWarning`，未作为失败处理。
- 证据：`.superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m10.log`、`task-3-fix-green-m10.rc`。

### diff 检查

```bash
git diff --check
```

- **真实 RC=0**，无输出。
- 限制：两个目标文件此前即为 untracked，`git diff --check` 不检查 untracked 文件内容；本次另以逆向 diff 还原并核对修复前 SHA-256，确认目标文件只有上述精确增量。

## 评审最小探针复跑

执行命令：`PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe - <<'PY' ... PY`，探针源码如下：

```python
from playtest.evidence import _numbered_sources_with_context, validate_evidence

sources = {"game_manager.js": "first\n\nsecret\n", "later.js": "hidden\n"}
prefix = "--- game_manager.js ---\n1: first\n2: "
text, context = _numbered_sources_with_context(sources, limit=len(prefix))
visible_ref = {"type": "source", "path": "game_manager.js", "line_start": 2,
               "line_end": 2, "excerpt": ""}
hidden_line_ref = {"type": "source", "path": "game_manager.js", "line_start": 3,
                   "line_end": 3, "excerpt": "secret"}
hidden_file_ref = {"type": "source", "path": "later.js", "line_start": 1,
                   "line_end": 1, "excerpt": "hidden"}
visible = validate_evidence(visible_ref, context, [])
hidden_line = validate_evidence(hidden_line_ref, context, [])
hidden_file = validate_evidence(hidden_file_ref, context, [])
print("text_repr=", repr(text))
print("context_repr=", repr(context))
print("context_splitlines=", context["game_manager.js"].splitlines())
print("visible=", visible)
print("hidden_line=", hidden_line)
print("hidden_file=", hidden_file)
assert text == prefix
assert context == {"game_manager.js": "first\n\n"}
assert visible.valid
assert not hidden_line.valid and hidden_line.reason == "source_bad_range"
assert not hidden_file.valid and hidden_file.reason == "source_not_in_context"
print("P1-1 probe: PASS")
```

- **真实 RC=0**。
- 实测输出：

```text
text_repr= '--- game_manager.js ---\n1: first\n2: '
context_repr= {'game_manager.js': 'first\n\n'}
context_splitlines= ['first', '']
visible= EvidenceValidation(valid=True, display='game_manager.js:2-2\n', reason='')
hidden_line= EvidenceValidation(valid=False, display='', reason='source_bad_range')
hidden_file= EvidenceValidation(valid=False, display='', reason='source_not_in_context')
P1-1 probe: PASS
```

## SHA-256

| 文件 | 修复前 SHA-256 | 修复后 SHA-256 |
|---|---|---|
| `playtest/evidence.py` | `7bd3bf9e318d575678f506bfea46d38eb2c0d432bcd1ae083354c5effc220c2b` | `966fb6e64a7f04b698db654453039c35cf16cda4f87ed818d45639ec4d7d4d3d` |
| `tests/m11_evidence.py` | `3fe1ed761702c79ccc2cdf51b132abf001b7c5ca802cf56b5a6817f2564f29f7` | `d73295f93aeada9733987b84fb7c1fa6c16c8fb59a7114617f709f3df9ea27df` |

| 证据文件 | SHA-256 |
|---|---|
| `task-3-fix-red.log` | `594d10c2f630f49184035b28962168aa31008f784770af65c889de5e7aa9e699` |
| `task-3-fix-red.rc` | `4355a46b19d348dc2f57c046f8ef63d4538ebb936000f3c9ee954a27460dd865` |
| `task-3-fix-green-m11.log` | `fa8ddd6be8e66b9ea123a3b3ec544d2d37e7460430a992c5c9d8ba4c278c1e75` |
| `task-3-fix-green-m11.rc` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `task-3-fix-green-m10.log` | `50cc8731791d5516debd486ffaac5d50b93ced6554b32229004dc283776f9824` |
| `task-3-fix-green-m10.rc` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |

## 限制

- 本次按指定范围运行 m11、m10 和评审最小探针；未额外执行完整浏览器 2048 实玩链路。
- m10 的 4 个 Linux 专属测试在当前 Windows 环境未运行；既有 Gradio 警告仍存在。
- 未修改工作树中其他既有任务文件；未进行提交或发布。

## task-3-review.md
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

## task-3-red.log

```text
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m11_evidence.py", line 8, in <module>
    from playtest.evidence import (
    ...<4 lines>...
    )
ModuleNotFoundError: No module named 'playtest.evidence'
```

## task-3-red.rc

```text
1
```

## task-3-green-m11.log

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
PASS test_budget_keeps_whole_later_blocks_when_they_fit
PASS test_source_files_reads_only_supported_files_with_forward_slash_keys
PASS test_analyze_prompt_receives_numbered_sources_without_report_wiring
m11_evidence: PASS
```

## task-3-green-m11.rc

```text
0
```

## task-3-green-m10.log

```text
D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:720: UserWarning: The parameters have been moved from the Blocks constructor to the launch() method in Gradio 6.0: head. Please pass these parameters to launch() instead.
  with gr.Blocks(title="PlayTest · AI 试玩员", head=_MOBILE_HEAD, delete_cache=(300, 1800)) as demo:
D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:720: UserWarning: The parameters have been moved from the Blocks constructor to the launch() method in Gradio 6.0: head. Please pass these parameters to launch() instead.
  with gr.Blocks(title="PlayTest · AI 试玩员", head=_MOBILE_HEAD, delete_cache=(300, 1800)) as demo:
PASS test_parse_valid
PASS test_drop_empty_coderef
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

## task-3-green-m10.rc

```text
0
```

## task-3-main-m11.log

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
PASS test_budget_keeps_whole_later_blocks_when_they_fit
PASS test_source_files_reads_only_supported_files_with_forward_slash_keys
PASS test_analyze_prompt_receives_numbered_sources_without_report_wiring
m11_evidence: PASS

RC=0
```

## task-3-fix-red.log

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
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m11_evidence.py", line 234, in <module>
    fn()
    ~~^^
  File "D:\AI游戏比赛\repo-upload-safety\tests\m11_evidence.py", line 179, in test_budget_preserves_displayed_trailing_blank_line
    assert visible.valid, visible
           ^^^^^^^^^^^^^
AssertionError: EvidenceValidation(valid=False, display='', reason='source_bad_range')
```

## task-3-fix-red.rc

```text
1
```

## task-3-fix-green-m11.log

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
PASS test_analyze_prompt_receives_numbered_sources_without_report_wiring
m11_evidence: PASS
```

## task-3-fix-green-m11.rc

```text
0
```

## task-3-fix-green-m10.log

```text
D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:720: UserWarning: The parameters have been moved from the Blocks constructor to the launch() method in Gradio 6.0: head. Please pass these parameters to launch() instead.
  with gr.Blocks(title="PlayTest · AI 试玩员", head=_MOBILE_HEAD, delete_cache=(300, 1800)) as demo:
D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:720: UserWarning: The parameters have been moved from the Blocks constructor to the launch() method in Gradio 6.0: head. Please pass these parameters to launch() instead.
  with gr.Blocks(title="PlayTest · AI 试玩员", head=_MOBILE_HEAD, delete_cache=(300, 1800)) as demo:
PASS test_parse_valid
PASS test_drop_empty_coderef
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

## task-3-fix-green-m10.rc

```text
0
```
