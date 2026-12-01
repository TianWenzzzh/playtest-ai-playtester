# Task 7 终审修复 Scoped Re-review Pack

## 评审身份与范围

- 工作树：`D:\AI游戏比赛\repo-upload-safety`
- branch：`fix/upload-safety-1123`
- HEAD：`157941ec35d525adea1d2d53ce5e4485492567e2`
- 本包是 controller 独立复核后的 scoped re-review 输入，不是新的全量终审。
- 只复审原终审 P1-1 / P1-2 / P1-3 / P2-1 是否关闭，以及 controller 新发现的 P1-2 同类旁路是否关闭；检查本批是否引入可复现回归。
- 不重新评审已关闭的 Task 1–6，不运行 full/release，不调用真实模型，不访问凭据或外部网络，不修改生产/测试代码，不 commit/push/deploy/publish。
- 允许只读仓库；只写本包指定的复审报告和必要探针日志。所有结论必须给 file:line 与可复现证据；不报风格偏好。

## 权威输入

1. 修复 brief：`task-7-final-fix-brief.md`
2. 实现报告：`task-7-final-fix-report.md`
3. 原独立终审：`task-7-final-review.md`
4. 原终审探针：`task-7-final-review-probes.py` / `.log` / `.rc`
5. 修复前哈希：`task-7-final-fix-before.sha256`
6. 本包末尾：相关生产/测试文件相对 HEAD 的完整 diff。由于候选包含前序未提交任务，diff 不限于本批；必须以 brief、当前文件与下述精确落点识别本批修改。
7. Controller 新鲜验证：
   - `task-7-controller-verify-m10_analyze.log/.rc`：51 PASS、4 Linux-only NOT_RUN、RC=0
   - `task-7-controller-verify-m11_evidence.log/.rc`：16 PASS、RC=0
   - `task-7-controller-verify-m12_fix_benchmark.log/.rc`：21 tests OK、RC=0（在 controller 新增第 22 条测试之前）
   - `task-7-controller-verify-m2_fix.log/.rc`：33 项 PASS、RC=0
8. Controller 追加修复的 RED/GREEN：
   - `task-7-controller-fix-no-patch-red.log/.rc`：22 tests，2 failures，RC=1；真实 `fix()` 的 notes 仍含 HTTP body / exception marker
   - `task-7-controller-fix-no-patch-green-m12_fix_benchmark.log/.rc`：22 tests OK、RC=0
   - `task-7-controller-fix-no-patch-green-m10_analyze.log/.rc`：51 PASS、4 NOT_RUN、RC=0
   - `task-7-controller-fix-no-patch-green-m2_fix.log/.rc`：33 项 PASS、RC=0

## 必须逐项核对的当前落点

### P1-1 上传行为证据

- `playtest/upload.py:526-550`：真实 `_isolated_trial()` worker payload 必须序列化 `result.action_trace`，父进程 JSON 往返后不得丢字段。
- `tests/m10_analyze.py:139-164`：必须走真实 `_isolated_trial()` → JSON 往返 → `SimpleNamespace` → `analyze_game()`，合法 behavior evidence 接受；既有空轨迹拒绝仍有效。
- 反例：若只改测试夹具、只改 analyzer、或 worker 仍不输出 `action_trace`，本项不得关闭。

### P1-2 分析器与修复器错误脱敏

- `playtest/llm.py`：`safe_client_error()` 是共享安全分类边界，只返回 HTTP 状态或 `LLMClient`。
- `playtest/analyze.py`：`_safe_degrade_reason()` 对非空错误使用共享分类；无错误保留固定“模型返回无法解析”；原始 body/异常 message 不得进入 `degrade_reason` 或 Markdown。
- `playtest/fixer.py`：`fix()` 无补丁分支的 `notes` 也不得保留原始 `last_error`；`FixResult.to_json()` 与 UI 备注均消费该 notes。
- `tests/m10_analyze.py:232-249`：HTTP 与非 HTTP marker 不得进入原因或报告。
- `tests/m12_fix_benchmark.py` 的 `SafetyTests.test_fix_no_patch_redacts_client_error_in_notes_and_json`：真实 `fix()`，不 mock 浏览器验证（此分支在浏览器验证前返回），HTTP 401 与 ConnectionError 两类均只输出安全分类，JSON 不含 marker。
- 反例：只修 analyzer 而留下 fixer notes 原文，本项不得关闭。

### P1-3 补丁路径边界

- `playtest/fixer.py:157-180`：`apply_patch()` 必须有必需 `allowed_paths`，拒绝绝对路径、冒号/盘符、反斜杠、NUL、空段、`.`、`..`，逐字属于白名单，resolve 后仍在 staged 内且为文件。
- `playtest/fixer.py` 的 `fix()` 必须传 `set(sources)`；全部调用点必须同步。
- `tests/m12_fix_benchmark.py` SafetyTests：合法嵌套正对照；越界/绝对/反斜杠/盘符/空段/dot/未白名单/空/dot/parent/NUL/非字符串负对照；外部与 staged 字节不变；真实 `fix()` 在浏览器重跑前拒绝。
- 反例：只检查词法 `..` 而不检查白名单/resolve，或只改测试调用而生产调用漏传，本项不得关闭。

### P2-1 回放预算语义

- `playtest/trace.py:77-153`：deadline 从 `replay()` 入口创建；初始化后检查；动作循环边界协作式检查；`replayed` 明确要求 `not timed_out`。
- `playtest/trace.py` 的 timeout claim 与 `playtest/ui.py` 的 timeout 文案必须明确：初始化或单步同步调用可能超过预算；不得声称硬中断、总回放时间已中止。
- `tests/m10_analyze.py:918-1015`：UI 文案、动作边界、初始化耗尽预算三条覆盖。
- 反例：仍可能在同步 reset/step 返回后才检查，却对外声称“已中止”，本项不得关闭。

## 输出契约

只写：
`D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-7-final-scoped-re-review.md`

报告必须包含：

```text
SPEC_COMPLIANCE=PASS|FAIL
CODE_QUALITY=APPROVED|CHANGES_REQUIRED
P0=<n> P1=<n> P2=<n>
P1-1=CLOSED|OPEN
P1-2=CLOSED|OPEN
P1-3=CLOSED|OPEN
P2-1=CLOSED|OPEN
CONTROLLER_NO_PATCH_LEAK=CLOSED|OPEN
```

每项给 file:line、实际代码事实、对应测试/日志与真实 RC。若发现新问题，必须给最小复现步骤和影响；没有复现的猜测不得列为 finding。最后列出未验证边界（Windows 上 Linux-only、真实模型、final full/release、外部发布）。

## 附：相关文件完整 candidate diff

以下 diff 是当前工作树相对 HEAD 的真实 `git diff -U8`，包含前序候选改动；本批范围以 brief 与上述落点为准。

diff --git a/playtest/analyze.py b/playtest/analyze.py
index 86635e9..d825f05 100644
--- a/playtest/analyze.py
+++ b/playtest/analyze.py
@@ -1,132 +1,155 @@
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
 
-from .llm import LLMClient, parse_json_object
+from .evidence import _numbered_sources_with_context, source_files, validate_evidence
+from .llm import LLMClient, parse_json_object, safe_client_error
 
 CATEGORIES = ("玩法", "平衡", "UX", "代码")
 
 
 @dataclass
 class Suggestion:
     category: str
     problem: str
     suggestion: str
     priority: str
     code_ref: str
+    evidence: dict[str, Any] = field(default_factory=dict)
+    evidence_text: str = ""
 
 
 @dataclass
 class AnalysisReport:
     summary: str
     detected_issues: list = field(default_factory=list)
     suggestions: list = field(default_factory=list)
     play_stats: dict = field(default_factory=dict)
     degraded: bool = False
     degrade_reason: str = ""
     unconfigured: bool = False
+    rejected_suggestions: list[dict[str, Any]] = field(default_factory=list)
+    evidence_counts: dict[str, int] = field(default_factory=dict)
 
 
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
 
 
+def _safe_degrade_reason(last_error: Any) -> str:
+    return safe_client_error(last_error) if last_error else "模型返回无法解析"
+
+
 def analyze_game(game_dir: Path, episode: Any, client: LLMClient) -> AnalysisReport:
     detected: list = []
     stats: dict = {}
     if episode is not None:
         stats = {"steps": episode.steps, "states": episode.distinct_states,
                  "reached_over": getattr(episode, "reached_over", None),
                  "reached_win": getattr(episode, "reached_win", None)}
         if getattr(episode, "defect", None):
             detected.append(episode.defect)
     if not client.cfg.available():
         return AnalysisReport(summary="（模型端点未配置，仅给出确定性检测；优化建议需配置模型）",
                               detected_issues=detected, play_stats=stats,
                               degraded=True, degrade_reason=client.cfg.reason_unavailable(),
                               unconfigured=True)
+    source_text, source_context = _numbered_sources_with_context(source_files(game_dir))
     obs = {"stats": stats, "defect": detected[0] if detected else None,
-           "render_note": getattr(episode, "render_note", "") if episode else ""}
-    raw = client.complete(_prompt(_read_sources(game_dir), obs), force_json=True, max_tokens=2000)
+           "render_note": getattr(episode, "render_note", "") if episode else "",
+           "action_trace": getattr(episode, "action_trace", []) if episode else []}
+    raw = client.complete(_prompt(source_text, obs), force_json=True, max_tokens=2000)
     data = parse_json_object(raw)
     if data is None:
         # 端点可用但调用失败（超时/HTTPError）或返回无法解析 ⇒ 降级标注，不静默空报告伪装实跑。
-        err = getattr(getattr(client, "stat", None), "last_error", "") or "模型返回无法解析"
+        err = getattr(getattr(client, "stat", None), "last_error", "")
         return AnalysisReport(summary="（模型调用失败，仅给出确定性检测；优化建议暂不可用）",
                               detected_issues=detected, play_stats=stats,
-                              degraded=True, degrade_reason=str(err)[:120])
+                              degraded=True, degrade_reason=_safe_degrade_reason(err))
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
 
 
-def render_report_md(r: AnalysisReport) -> str:
+def render_report_md(r: AnalysisReport, *, trial_completed: bool = True) -> str:
     lines = ["## 🎮 AI 体检报告", "", r.summary or "（无总结）", ""]
     if r.play_stats:
         lines.append(f"AI 试玩了 {r.play_stats.get('steps', 0)} 步，见到 {r.play_stats.get('states', 0)} 种状态。")
         lines.append("")
     lines.append("### 🔴 检测到的报错/崩溃（确定性，可复现）")
-    if r.detected_issues:
+    if not trial_completed:
+        lines.append("- 试玩未完成，本次无法判断是否有崩溃或报错。")
+    elif r.detected_issues:
         for d in r.detected_issues:
             lines.append(f"- `{d.get('kind')}`：{d.get('detail', {}).get('note', '')}")
     else:
         lines.append("- 未发现崩溃/报错。（诚实负：不代表证明无缺陷，只是本次视界内未发现）")
     lines.append("")
     lines.append("### 💡 优化建议（AI 建议·供参考）")
     if r.degraded:
         if r.unconfigured:
             lines.append(f"- ⚠️ 模型端点未配置，优化建议暂不可用（{r.degrade_reason}）。")
         else:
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
diff --git a/playtest/fixer.py b/playtest/fixer.py
index e83eeeb..ef19e14 100644
--- a/playtest/fixer.py
+++ b/playtest/fixer.py
@@ -55,16 +55,17 @@ class ManualProposer:
 class LLMProposer:
     """模型出最小补丁。
 
     约束：只允许"精确替换一段原文"，不允许输出整份文件 ——
     整份重写会让 diff 无法审查，也没法断言"只动了必须动的"。
     """
 
     name = "llm"
+    PROMPT_VERSION = "fix-proposer/1"
 
     def __init__(self, client: Any = None, max_diff_chars: int = 1200) -> None:
         from .llm import LLMClient
 
         self.client = client or LLMClient()
         self.max_diff_chars = max_diff_chars
 
     def propose(self, pack, sources):
@@ -148,25 +149,32 @@ def stage_sources(game_dir: pathlib.Path, dest: pathlib.Path) -> dict[str, str]:
         target = dest / rel
         target.parent.mkdir(parents=True, exist_ok=True)
         shutil.copyfile(f, target)
         if f.suffix.lower() in (".html", ".js", ".css", ".json", ".md"):
             sources[str(rel).replace("\\", "/")] = f.read_text(encoding="utf-8", errors="replace")
     return sources
 
 
-def apply_patch(staged: pathlib.Path, patch: dict[str, Any]) -> None:
+def apply_patch(staged: pathlib.Path, patch: dict[str, Any], allowed_paths: set[str]) -> None:
     """逐字替换，且断言锚点恰好出现一次。
 
     old 出现 0 次 = 补丁打在了不存在的地方（等于没改）；
     出现 2 次 = 会改到不该改的地方。两种都必须炸，不能静默通过。
     """
-    path = staged / patch["path"]
-    if not path.exists():
-        raise FileNotFoundError(f"补丁目标不存在: {patch['path']}")
+    rel = patch.get("path")
+    if (not isinstance(rel, str) or not rel or rel.startswith("/") or ":" in rel
+            or "\\" in rel or "\0" in rel
+            or any(part in {"", ".", ".."} for part in rel.split("/"))
+            or rel not in allowed_paths):
+        raise ValueError(f"补丁目标不在受信源文件白名单中: {rel!r}")
+    root = staged.resolve()
+    path = (staged / rel).resolve()
+    if not path.is_relative_to(root) or not path.is_file():
+        raise ValueError(f"补丁目标不是 staged 内的文件: {rel!r}")
     text = path.read_text(encoding="utf-8")
     old, new = patch["old"], patch["new"]
     if old == new:
         raise ValueError("补丁是空操作（old == new），这类'修复'永远不会改变判据")
     n = text.count(old)
     if n != 1:
         raise ValueError(f"锚点出现 {n} 次，要求恰好 1 次：{patch['path']} :: {old[:60]!r}")
     path.write_text(text.replace(old, new, 1), encoding="utf-8")
@@ -228,26 +236,29 @@ def fix(
     game_dir = game_dir.resolve()
     staged = workdir / "staged"
     if staged.exists():
         shutil.rmtree(staged)
     sources = stage_sources(game_dir, staged)
 
     patch = proposer.propose(pack, sources)
     if not patch:
+        stat = getattr(getattr(proposer, "client", None), "stat", None)
+        last_error = getattr(stat, "last_error", "")
+        from .llm import safe_client_error
+
         return FixResult(
             ok=False, proposer=proposer.name, patch={},
             defect_before=pack["defect"], defect_after=None,
             notes=[f"{proposer.name} 未给出补丁",
-                   getattr(getattr(proposer, "client", None), "stat", None)
-                   and proposer.client.stat.last_error or ""],
+                   safe_client_error(last_error) if last_error else ""],
         )
     patch.setdefault("proposer", proposer.name)
 
-    apply_patch(staged, patch)
+    apply_patch(staged, patch, set(sources))
     patched_url = (staged / "index.html").resolve().as_uri()
 
     after = rerun_defect(patched_url, pack)
     reg = regression(patched_url, regression_seeds or [pack["initial_state"]["seed"] + i for i in range(1, 6)])
 
     ok, why = fix_verdict(after, reg)
     notes = list(why)
     if patch.get("proposer") == "manual":
diff --git a/playtest/llm.py b/playtest/llm.py
index 304daa9..d8b3c11 100644
--- a/playtest/llm.py
+++ b/playtest/llm.py
@@ -128,16 +128,22 @@ class LLMClient:
         except (urllib.error.URLError, ConnectionResetError, ConnectionAbortedError,
                 BrokenPipeError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
             self.stat.failures += 1
             self.stat.last_error = f"{type(exc).__name__}: {exc}"[:200]
             return None
 
 
 _JSON_RE = re.compile(r"\{.*\}", re.S)
+_HTTP_STATUS = re.compile(r"^HTTP(?:Error)?\s+(\d{3})(?::|\s|$)")
+
+
+def safe_client_error(last_error: Any) -> str:
+    match = _HTTP_STATUS.match(str(last_error or ""))
+    return f"HTTP {match.group(1)}" if match else "LLMClient"
 
 
 def parse_json_object(text: str | None) -> dict[str, Any] | None:
     """模型偶尔会把 JSON 包在 ```json 里，或前后带解释。
 
     容错只做"取第一个花括号块"这一层，不做猜测性修复 —— 猜出来的 action 会污染轨迹。
     """
     if not text:
diff --git a/playtest/trace.py b/playtest/trace.py
index 49c67e7..a595ab8 100644
--- a/playtest/trace.py
+++ b/playtest/trace.py
@@ -10,16 +10,19 @@ import json
 import pathlib
 import time
 from typing import Any
 
 from .env import BrowserEnv, Snapshot
 from .hashing import digest
 
 SCHEMA = "gspp/repro/1"
+MAX_PACK_ACTIONS = 1000
+MAX_PACK_FRAME = 100_000
+MAX_REPLAY_SECONDS = 120
 
 
 class TraceRecorder:
     def __init__(self, env: BrowserEnv, seed: int) -> None:
         self.env = env
         self.seed = int(seed)
         self.actions: list[dict[str, Any]] = []
         self.start = env.reset(seed)
@@ -72,16 +75,17 @@ class TraceRecorder:
 
 
 def replay(env: BrowserEnv, pack: dict[str, Any]) -> dict[str, Any]:
     """按复现包重跑，逐帧比哈希。返回 verification 块。
 
     这里刻意不复用录制时的那个 env 实例 —— 调用方必须新建一个 env，
     否则"关掉重开也能复现"这句话没有被真正测过。
     """
+    deadline = time.monotonic() + MAX_REPLAY_SECONDS
     seed = pack["initial_state"]["seed"]
     # 先干净起，再决定要不要把复现包里的持久状态装回去
     env.reset(seed, fresh_storage=True)
     baseline = env.read().hash
     persistent = pack["initial_state"].get("persistent")
     has_storage = bool(persistent and (persistent.get("localStorage")
                                        or persistent.get("sessionStorage")))
     injected = False
@@ -96,71 +100,85 @@ def replay(env: BrowserEnv, pack: dict[str, Any]) -> dict[str, Any]:
             env.reboot(seed)
             injected = True
     # 初始状态必须在动手之前取。放在循环之后读，读到的是终局，
     # 于是"初始状态一致"这条永远为假 —— 仪器自己把可复现的东西判成不可复现。
     initial_ok = env.read().hash == pack["initial_state"]["hash"]
     expected = pack["actions"]
     matched = 0
     mismatch = None
+    timed_out = time.monotonic() >= deadline
 
     for i, rec in enumerate(expected):
+        if time.monotonic() >= deadline:
+            timed_out = True
+            break
         snap = env.step(rec["action"])
         # 🔴 复现包记的是"这一步读到第几帧"，回放就要补到那一帧再比。
         # 不能假设两边推进量一样：录制时检测器自己也会推进帧
         # （ui_dead_end 要空推 40 帧确认"真的没反应"），
         # 动画/飘字类界面差 1 帧就对不上，而少推进的那段是**观测的成本**，
         # 不是游戏的动作 —— 把它记进时间线里才是诚实的做法。
         want = rec.get("frame")
         if want is not None:
             drift = int(want) - int(snap.frame)
             if drift > 0:
                 env._advance(drift)
                 snap = env.read()
+        if time.monotonic() >= deadline:
+            timed_out = True
+            break
         if snap.hash == rec["hash_after"]:
             matched += 1
         else:
             mismatch = {
                 "i": i,
                 "action": rec["action"],
                 "expected": rec["hash_after"],
                 "actual": snap.hash,
             }
             break
 
     total = len(expected)
-    replayed = bool(initial_ok and mismatch is None and matched == total)
+    replayed = bool(not timed_out and initial_ok and mismatch is None and matched == total)
     return {
         "replayed": replayed,
         "initial_hash_matched": initial_ok,
         "steps_matched": matched,
         "steps_total": total,
-        "hashes_match": mismatch is None,
+        "hashes_match": mismatch is None and not timed_out,
         "mismatch": mismatch,
+        "timed_out": timed_out,
+        "timeout_seconds": MAX_REPLAY_SECONDS,
         "storage_injected": injected,
-        "determinism_class": _classify(env, replayed, initial_ok, persistent),
+        "determinism_class": _classify(env, replayed, initial_ok, persistent, timed_out),
     }
 
 
-def _classify(env: BrowserEnv, replayed: bool, initial_ok: bool, persistent: Any) -> dict[str, Any]:
+def _classify(env: BrowserEnv, replayed: bool, initial_ok: bool, persistent: Any,
+              timed_out: bool = False) -> dict[str, Any]:
     """给这份证据定级。
 
     🔴 复现失败有几种完全不同的成因，混成一个 false 会误导使用者：
       · 持久状态没装回去 —— 补上 persistent 就能复现；
       · 应用有异步依赖（promise / React 调度器 / 网络响应顺序）。
         🔴 这一条只有在"同一条回放路径重跑两次仍然分歧"时才允许写。
         11-05 夜实测：先前归给异步的分歧，真因是**回放路径与录制路径不一致**
         （无条件装载持久状态并多推一段帧、且没按包里记录的帧时间线补齐）。
         归因归错了，比不归因更糟——它会让人放弃一个其实可以闭合的判据。
     真正的异步依赖不是包坏了，是证据强度本来就低一档 —— 它仍然证明"这个缺陷存在过"，
     只是不能保证"逐帧重放必然再现"。必须自己说清楚，别等别人去发现。
     """
     if replayed:
         return {"level": "bit_reproducible",
                 "claim": "同一 (初始状态, 种子, 动作序列) 在新实例里逐帧哈希全等"}
+    if timed_out:
+        return {"level": "unverified",
+                "claim": f"回放超过 {MAX_REPLAY_SECONDS} 秒预算；预算从初始化开始，"
+                         "在动作边界协作式检查，初始化或单步调用可能超过该预算"}
     if not initial_ok:
         return {"level": "unverified",
                 "claim": "连初始状态都对不上 —— 这份包不能作为证据使用，先查探针注入与 frame 解析"}
     storage_present = bool(persistent and (persistent.get("localStorage") or persistent.get("sessionStorage")))
     return {
         "level": "async_dependent",
         "claim": "缺陷存在过（初始状态一致、前缀可重放），但同一回放路径重跑仍在此处分歧，"
                  "因此不保证位级再现",
@@ -207,23 +225,33 @@ def validate_pack(pack: Any) -> None:
     seed = initial.get("seed")
     if not isinstance(seed, int) or isinstance(seed, bool):
         raise PackValidationError("缺 initial_state.seed（整数）")
     if not isinstance(initial.get("hash"), str) or not initial["hash"]:
         raise PackValidationError("缺 initial_state.hash（非空字符串）")
     actions = pack.get("actions")
     if not isinstance(actions, list) or not actions:
         raise PackValidationError("缺 actions（非空动作序列）")
+    if len(actions) > MAX_PACK_ACTIONS:
+        raise PackValidationError(f"actions 超过 {MAX_PACK_ACTIONS} 条上限")
     for i, a in enumerate(actions):
         if not isinstance(a, dict):
             raise PackValidationError(f"actions[{i}] 必须是对象")
         if not isinstance(a.get("action"), str):
             raise PackValidationError(f"actions[{i}].action 必须是字符串")
         if not isinstance(a.get("hash_after"), str):
             raise PackValidationError(f"actions[{i}].hash_after 必须是字符串")
+        frame = a.get("frame")
+        if frame is not None and (not isinstance(frame, int) or isinstance(frame, bool)
+                                  or not 0 <= frame <= MAX_PACK_FRAME):
+            raise PackValidationError(f"actions[{i}].frame 须在 0..{MAX_PACK_FRAME}")
+    initial_frame = initial.get("frame")
+    if initial_frame is not None and (not isinstance(initial_frame, int) or isinstance(initial_frame, bool)
+                                      or not 0 <= initial_frame <= MAX_PACK_FRAME):
+        raise PackValidationError(f"initial_state.frame 须在 0..{MAX_PACK_FRAME}")
     defect = pack.get("defect")
     if not isinstance(defect, dict):
         raise PackValidationError("缺 defect 对象（或类型错）")
     if not isinstance(defect.get("signature"), str) or not defect["signature"]:
         raise PackValidationError("缺 defect.signature（非空字符串）")
     if not isinstance(defect.get("kind"), str) or not defect["kind"]:
         raise PackValidationError("缺 defect.kind（非空字符串）")
 
diff --git a/playtest/ui.py b/playtest/ui.py
index a55fc74..a63eaea 100644
--- a/playtest/ui.py
+++ b/playtest/ui.py
@@ -1,870 +1,915 @@
-"""创空间 Web 界面。
-
-设计约束（不是审美选择，是平台限制逼出来的）：
-  · 创空间免费档 2 vCPU / 16 GB ⇒ 同时只允许一个浏览器实例，用信号量挡；
-  · 页面闲置会休眠 ⇒ 首屏不做任何重活，只列夹具；
-  · 评委只有几分钟 ⇒ 主路径就是三个按钮：试玩 → 复现 → 修复。
-
-🔴 一条诚实规矩：界面上任何"修复"都必须写明补丁来自模型还是人工。
-"""
-from __future__ import annotations
-
-import json
-import pathlib
-import threading
-from concurrent.futures import ThreadPoolExecutor
-from typing import Any
-
-import gradio as gr
-
-from .agent import POLICIES, run_episode, verify_pack
-from .fixer import LLMProposer, ManualProposer, fix
-from .llm import LLMClient
-from .trace import PackValidationError, pack_id, save_pack, validate_pack
-
-ROOT = pathlib.Path(__file__).resolve().parent.parent
-GAMES_DIR = ROOT / "games"
-WORK = ROOT / "out" / "ui"
-
-# 2 vCPU 上同时开两个 Chromium 会互相拖慢甚至超时；宁可排队。
-_BROWSER_SLOT = threading.Semaphore(1)
-
-# 🔴 Playwright 同步对象绑线程（实测：换线程复用直接 greenlet "Cannot switch to a different thread"），
-# 而 Gradio 每个事件都丢给一个新的 anyio worker 线程 —— 于是"第二次点击就崩"。
-# 所有碰浏览器的活都固定跑在这一条线程上，信号量继续管并发，这条线程管亲和。
-_PW_THREAD = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pw")
-
-
-def _pw(fn, /, *args, **kwargs):
-    return _PW_THREAD.submit(fn, *args, **kwargs).result()
-
-# 每个夹具的缺陷开关臂（与 benchmark/run.py 的 SUITE 保持同源）
-ARMS: dict[str, list[tuple[str, str]]] = {
-    "blocky-jump": [("有缺陷臂 maxgap=6", "?maxgap=6"), ("干净臂 maxgap=3", "?maxgap=3")],
-    "maze-exit": [("有缺陷臂 keywall", "?plant=keywall"), ("干净臂 none", "?plant=none")],
-    "clicker-quest": [("有缺陷臂 deadend", "?plant=deadend"), ("干净臂 none", "?plant=none")],
-    "vault-run": [("分辨力臂 sealed", "?plant=sealed"), ("干净臂 none", "?plant=none")],
-}
-
-_client = LLMClient()
-
-# 白话缺陷释义：把六类判据术语翻译成人话（界面结果区与「基准与判据」共用同一份）。
-_KIND_PLAIN: dict[str, str] = {
-    "crash": "游戏直接崩溃或报错弹出来了——就像 App 闪退。",
-    "invariant_violation": "游戏违反了它自己声明的规则（比如血量不该为负，却变成了负数）。",
-    "softlock": "卡死了：玩家既赢不了也死不掉，像走进一条永远出不去的死胡同。",
-    "unwinnable": "怎么都赢不了：能到达的结局全是失败，再努力也没用。",
-    "ui_dead_end": "有个按钮看着能点、点了却毫无反应——功能根本没接上。",
-    "balance_break": "数值失衡：某个策略强得离谱或弱得没法玩，破坏了平衡。",
-}
-
-# 一键演示预设（借鉴研伴 EXAMPLE_CHIPS）：点一下选好场景，再点 ① 即可看 AI 找 bug。
-# (chip 文案, 游戏, 臂 value, 策略, 种子, 选好后提示)
-_PRESETS: list[tuple[str, str, str, str, int, str]] = [
-    ("🎮 跳跃游戏 · 藏了个过不去的坎", "blocky-jump", "?maxgap=6", "curiosity", 20261105,
-     "已选好「跳跃游戏」的有缺陷版本。点 **① 开始试玩**，看 AI 自己玩、自己发现那个跳不过去的坎。"),
-    ("🧩 迷宫 · 有堵拿不到钥匙的墙", "maze-exit", "?plant=keywall", "curiosity", 20261105,
-     "已选好「迷宫」的有缺陷版本。点 **① 开始试玩**，看 AI 怎么撞上那堵需要钥匙却拿不到的墙。"),
-    ("🖱️ 点击游戏 · 有个点了没反应的按钮", "clicker-quest", "?plant=deadend", "curiosity", 20261105,
-     "已选好「点击游戏」。点 **① 开始试玩**，看 AI 找出那个看着能点、实际没接功能的按钮。"),
-]
-
-
-def _apply_preset(game: str, arm: str, policy: str, seed: int, hint: str):
-    return (gr.update(value=game), gr.update(value=arm), gr.update(value=policy),
-            gr.update(value=seed), hint)
-
-
-def game_names() -> list[str]:
-    return sorted(p.parent.name for p in GAMES_DIR.glob("*/index.html"))
-
-
-def url_for(game: str, arm: str) -> str:
-    return (GAMES_DIR / game / "index.html").resolve().as_uri() + arm
-
-
-def web_url_for(game: str, arm: str) -> str:
-    abs_path = str((GAMES_DIR / game / "index.html").resolve())
-    return f"/gradio_api/file={abs_path}{arm}"
-
-
-def _arm_dict(arm: str) -> dict[str, str]:
-    out: dict[str, str] = {}
-    for part in arm.lstrip("?").split("&"):
-        if "=" in part:
-            k, v = part.split("=", 1)
-            out[k] = v
-    return out
-
-
-def embed(game: str, arm: str) -> str:
-    """把夹具内联进 iframe，而不是让它去请求一个文件 URL。
-
-    🔴 实测原因：`launch(allowed_paths=...)` 并没能放行 /gradio_api/file=，
-    浏览器拿到 403 ⇒ 演示页只剩一个空壳，而服务本身看起来完全正常。
-    这种"服务活着、内容全 403"的失败在本地点一下就能看见，在部署后才看见就晚了。
-
-    臂的开关改成随 HTML 一起注入（window.__GSPP_ARM__），
-    因为内联文档没有 query string 可用。
-    """
-    import html as _html
-
-    path = GAMES_DIR / game / "index.html"
-    raw = path.read_text(encoding="utf-8", errors="replace")
-    inject = (f"<script>window.__GSPP_ARM__={json.dumps(_arm_dict(arm))};"
-              # 🔴 预览这份内联副本时没有探针，游戏自己会喊
-              # "Cannot read properties of undefined (reading 'register')"（实测进了评委的控制台）。
-              # 给一个空实现把预览和检测隔开：预览只负责给人看，注册由服务端那个实例做。
-              "window.__GSPP__=window.__GSPP__||{register:function(){return {};}};</script>")
-    if "<head>" in raw:
-        raw = raw.replace("<head>", "<head>" + inject, 1)
-    else:
-        raw = inject + raw
-    return (f'<iframe srcdoc="{_html.escape(raw, quote=True)}" width="100%" height="380" '
-            f'style="border:1px solid #cbd5e1;border-radius:8px;background:#fff"></iframe>')
-
-
-def _state_table(data: Any) -> str:
-    if not isinstance(data, dict):
-        return "```\n" + str(data)[:600] + "\n```"
-    rows = "\n".join(f"| `{k}` | `{json.dumps(v, ensure_ascii=False)[:80]}` |" for k, v in data.items())
-    return "| 字段 | 值 |\n|---|---|\n" + rows
-
-
-def _decision_table(trace: dict[str, Any]) -> str:
-    ds = trace.get("decisions") or []
-    if not ds:
-        return "_（本次策略不产出决策理由，见下方统计）_"
-    body = "\n".join(
-        f"| {d.get('i')} | `{d.get('action')}` | {d.get('source')} | {str(d.get('reason'))[:70]} |"
-        for d in ds[-20:]
-    )
-    return "| # | 动作 | 来源 | 理由 |\n|---|---|---|---|\n" + body
-
-
-def _llm_banner() -> str:
-    if _client.cfg.available():
-        return f"✅ 推理端点可用 · 模型 `{_client.cfg.model}`"
-    return ("⚠️ **推理端点未配置** —— 当前 `llm` / `llm_memory` 两列实际等价于 `curiosity`。"
-            f"原因：{_client.cfg.reason_unavailable()}。"
-            "配上 `PLAYTEST_BASE_URL` / `PLAYTEST_API_KEY`（DGX Spark 上的 SGLang 或魔搭 API Inference）即为真 LLM 臂。")
-
-
-def _static_evidence() -> str:
-    path = ROOT / "evidence" / "corpus.json"
-    try:
-        corpus = json.loads(path.read_text(encoding="utf-8"))
-    except (OSError, json.JSONDecodeError) as exc:
-        return ("### 本地封存证据（不是本次实时运行）\n\n"
-                f"⚠️ 封存台账不可读：`{type(exc).__name__}`。这里不伪造缺陷或复现读数。")
-    rows = []
-    for game in corpus.get("games") or []:
-        confirmation = (game.get("author_confirmation") or {}).get("status") or "not_requested"
-        levels = "、".join(sorted({r.get("level", "未分级") for r in game.get("replays") or []})) or "无"
-        rows.append(
-            f"| {game.get('title') or game.get('id')} | {len(game.get('defects') or [])} 条缺陷 | "
-            f"{len(game.get('replays') or [])} 条复现记录 | `{levels}` | 作者确认：`{confirmation}` |"
-        )
-    body = ("\n".join(rows) if rows else "| 暂无 | 0 条缺陷 | 0 条复现记录 | — | — |")
-    # 撤回之后表里是「0 条缺陷」。不披露撤回，读者会把它读成「没测出东西」——
-    # 那是用省略造成的假印象。计数与指针都从台账现取，台账没有撤回块就不多说一句。
-    wd = corpus.get("withdrawal") or {}
-    disclosure = ""
-    if wd.get("ledger"):
-        disclosure = (
-            f"\n\n🔴 {wd.get('claims_withdrawn', 0)} 条已公开主张全部撤回"
-            "（复核判定为仪器假阳性，不是游戏缺陷）；逐枚成因、证据形态与仪器修复见 "
-            f"`{wd['ledger']}`。表内计数是撤回后的现读。"
-        )
-    return (
-        "### 本地封存证据（不是本次实时运行）\n\n"
-        "以下来自 `evidence/corpus.json` 的封存台账；它证明对应留档，不代表公开验收或作者确认。\n\n"
-        "| 外部作品 | 已留档发现 | 已留档回放 | 复现等级 | 证据边界 |\n|---|---:|---:|---|---|\n"
-        + body
-        + disclosure
-    )
-
-
-def do_scan(game: str, arm: str, policy: str, seed: float) -> tuple[str, str, str, str, str | None]:
-    if not _BROWSER_SLOT.acquire(timeout=90):
-        return ("⏳ 前面还有任务在跑（2 vCPU 只允许一个浏览器），请稍后重试。", "", "", "", None)
-    try:
-        url = url_for(game, arm)
-        cls = POLICIES[policy]
-        kw: dict[str, Any] = {"seed": int(seed)}
-        if policy in ("llm", "llm_memory"):
-            kw.update({"client": _client, "memory": policy == "llm_memory"})
-        res = _pw(run_episode, url, int(seed), cls(**kw), max_steps=40)
-
-        if res.error:
-            return f"❌ 运行出错：`{res.error}`", "", "", "", None
-
-        frame_html = embed(game, arm)
-
-        if not res.defect:
-            verdict = ("## 本局结论：**未开火** ✅\n\n"
-                       "> 💡 **人话版**：这一局 AI 没发现 bug。"
-                       + ("这是**干净臂**（正常游戏），没报错就是正确行为。" if arm.endswith("none") or "maxgap=3" in arm
-                          else "这一局没找到缺陷 —— 换个种子或换种策略再试。"))
-            return frame_html, verdict, _state_table(res.pack["initial_state"]["snapshot"] if res.pack else {}), \
-                f"步数 {res.steps} · 见到状态 {res.distinct_states} · 探测 {res.probes} 次 · {res.wall_ms} ms", None
-
-        d = res.defect
-        verdict = (
-            f"## 本局结论：**{d['kind']}** 🔴\n\n"
-            f"> 💡 **人话版**：{_KIND_PLAIN.get(d['kind'], 'AI 发现了一个问题。')}\n\n"
-            f"- 签名：`{d['signature']}`\n"
-            f"- 首次出现帧：`{d.get('first_seen_step')}`\n"
-            f"- 走到那里的动作数：`{len(res.pack['actions'])}`\n\n"
-            f"**判据说明**：{d.get('detail', {}).get('note', '')}\n\n"
-            "下一步点 **② 一键复现** —— 会**新开一个浏览器实例**，"
-            "用下面这份初始状态 + 种子 + 动作序列重跑，逐帧比状态哈希，证明这个 bug 谁都能重现。"
-        )
-        stream = (f"步数 {res.steps} · 状态 {res.distinct_states} · 探测 {res.probes} 次 · "
-                  f"{res.wall_ms} ms\n\n" + _decision_table(res.policy_trace or {}))
-        if res.render_note:
-            stream = f"{res.render_note}\n\n{stream}"
-
-        WORK.mkdir(parents=True, exist_ok=True)
-        path = save_pack(res.pack, WORK / f"{game}-{int(seed)}-{pack_id(res.pack)}.json")
-        return frame_html, verdict, _state_table(d.get("detail", {}).get("state", {})), stream, str(path)
-    finally:
-        _BROWSER_SLOT.release()
-
-
-def _note_json(reason: str) -> str:
-    """🔴 gr.JSON 拿到空串会自己抛 "Invalid JSON string"（实测：评委不按顺序点就看见一屏红）。
-    所有"这一步没做"的分支都要回一份能渲染的 JSON。"""
-    return json.dumps({"skipped": True, "reason": reason}, ensure_ascii=False, indent=2)
-
-
-def do_replay(pack_path: str | None, pasted: str) -> tuple[str, str]:
-    src = pack_path if pack_path and pathlib.Path(pack_path).exists() else None
-    if not src and pasted.strip():
-        WORK.mkdir(parents=True, exist_ok=True)
-        src = str(WORK / "pasted.json")
-        pathlib.Path(src).write_text(pasted, encoding="utf-8")
-    if not src:
-        return ("先跑一次试玩，或把复现包 JSON 贴进来。", _note_json("还没有复现包"))
-    try:
-        pack = json.loads(pathlib.Path(src).read_text(encoding="utf-8"))
-    except (OSError, json.JSONDecodeError) as exc:
-        return (f"复现包读不出来：`{exc}`", _note_json(f"复现包读不出来：{exc}"))
-    try:
-        validate_pack(pack)
-    except PackValidationError as exc:
-        return (f"复现包结构不完整：`{exc}`", _note_json(f"复现包结构不完整：{exc}"))
-
-    if not _BROWSER_SLOT.acquire(timeout=90):
-        return ("⏳ 浏览器槽位被占用，请稍后重试。", _note_json("浏览器槽位被占用"))
-    try:
-        v = _pw(verify_pack, pack["game"]["url"], pack)
-    finally:
-        _BROWSER_SLOT.release()
-
-    ok = v["replayed"]
-    head = ("## 回放校验：**通过** ✅\n\n" if ok else "## 回放校验：**不一致** 🔴\n\n")
-    plain = ("> 💡 **人话版**：新开一个浏览器重跑，游戏逐帧走出一模一样的过程——"
-             "这个 bug 铁证如山，拿这份记录谁都能重现。\n\n" if ok else
-             "> 💡 **人话版**：这次重跑和原来对不上，这份记录不能当证据。\n\n")
-    detail = (
-        plain
-        + f"- 初始状态哈希一致：`{v['initial_hash_matched']}`\n"
-        f"- 动作帧哈希一致：`{v['steps_matched']}/{v['steps_total']}`\n"
-        f"- mismatch：`{json.dumps(v.get('mismatch'), ensure_ascii=False)[:200]}`\n\n"
-        + ("**含义**：任何人拿这份包（初始状态 + 种子 + 动作序列）重跑，"
-           "都会逐帧得到同一个状态序列。这就是赛题 C 要的『可复现』。\n\n"
-           "也可以把它丢进 CI：`playtest replay pack.json` 在不可复现时退出码为 1。"
-           if ok else "**含义**：这份包不能保证复现，不要把它当证据。")
-    )
-    return (head + detail, json.dumps(v, ensure_ascii=False, indent=2))
-
-
-def do_fix(game: str, pack_path: str | None, old: str, new: str) -> tuple[str, str]:
-    if not pack_path or not pathlib.Path(pack_path).exists():
-        return ("先跑一次试玩拿到复现包。", _note_json("还没有复现包"))
-    if not old or not new:
-        return ("补丁的 old / new 都不能为空 —— 空补丁永远不会改变判据。",
-                _note_json("补丁两端都不能为空"))
-
-    try:
-        pack = json.loads(pathlib.Path(pack_path).read_text(encoding="utf-8"))
-    except (OSError, json.JSONDecodeError) as exc:
-        return (f"复现包读不出来：`{exc}`", _note_json(f"复现包读不出来：{exc}"))
-    try:
-        validate_pack(pack)
-    except PackValidationError as exc:
-        return (f"复现包结构不完整：`{exc}`", _note_json(f"复现包结构不完整：{exc}"))
-
-    proposer_name = "manual"
-    proposer: Any = ManualProposer({"path": "index.html", "old": old, "new": new})
-    if _client.cfg.available():
-        proposer = LLMProposer(_client)
-        proposer_name = "llm"
-
-    if not _BROWSER_SLOT.acquire(timeout=120):
-        return ("⏳ 浏览器槽位被占用。", _note_json("浏览器槽位被占用"))
-    try:
-        res = _pw(fix, GAMES_DIR / game, pack, proposer, WORK / "fix")
-    finally:
-        _BROWSER_SLOT.release()
-
-    origin = "模型生成" if proposer_name == "llm" else "**人工提供**（本次只验证闭环机器，不代表模型的修复能力）"
-    plain = ("> 💡 **人话版**：补丁打上去后，原来那个 bug 消失了（红转绿），"
-             "而且换别的玩法重测也没把别处改坏。\n\n" if res.ok else
-             "> 💡 **人话版**：补丁打上去后 bug 还在（仍然红），需要再想办法。\n\n")
-    md = [
-        f"## 修复结果：{'红转绿 ✅' if res.ok else '仍然红 🔴'}",
-        plain,
-        f"- 补丁来源：{origin}",
-        f"- 修复前判据：`{(res.defect_before or {}).get('kind')}`",
-        f"- 修复后判据：`{(res.defect_after or {}).get('kind') if res.defect_after else '不再开火'}`",
-        f"- 回归（其余种子）：`{json.dumps(res.regression, ensure_ascii=False)}`",
-    ]
-    if res.patch:
-        md.append("\n**diff**\n```diff\n- " + str(res.patch.get("old", ""))[:400] +
-                  "\n+ " + str(res.patch.get("new", ""))[:400] + "\n```")
-    md.append("\n" + "\n".join(f"- 备注：{n}" for n in res.notes))
-    return ("\n".join(md), json.dumps(res.to_json(), ensure_ascii=False, indent=2))
-
-
-# ── 视觉系统：深色智能体控制台（借鉴 Claude / Qoder / DeepSeek 的控制台语言）──
-# 色板取自"深夜调试终端"：深海军蓝底 + 电蓝主色 + 紫罗兰次色 + 琥珀警示 + 绿成功 + 红危险。
-_CSS = """
-:root{
-  --pt-bg:#0b0e14; --pt-surface:#12161f; --pt-surface2:#171c28; --pt-border:#242c3d;
-  --pt-text:#e7eaf2; --pt-muted:#8f97ab; --pt-accent:#4f8cff; --pt-accent2:#8b7bff;
-  --pt-ok:#34d399; --pt-warn:#fbbf24; --pt-danger:#f87171; --pt-cyan:#22d3ee;
-}
-.gradio-container{max-width:1480px!important;margin:0 auto!important;padding:20px 26px 40px!important;
-  background:var(--pt-bg)!important;font-family:system-ui,-apple-system,'Segoe UI',sans-serif!important;color:var(--pt-text)!important;}
-.gradio-container::before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;
-  background:radial-gradient(900px 420px at 12% -8%,rgba(79,140,255,.14),transparent 60%),
-             radial-gradient(800px 400px at 88% -10%,rgba(139,123,255,.12),transparent 60%),
-             radial-gradient(700px 500px at 50% 110%,rgba(34,211,238,.06),transparent 60%);}
-.gradio-container>*{position:relative;z-index:1;}
-footer{display:none!important;}
-/* header */
-.pt-header{display:flex;align-items:center;gap:16px;padding:18px 22px;margin-bottom:14px;
-  background:linear-gradient(120deg,#141a29,#10141d 55%,#131a2b);border:1px solid var(--pt-border);
-  border-radius:16px;box-shadow:0 8px 30px rgba(0,0,0,.35);}
-.pt-logo{width:46px;height:46px;flex:0 0 auto;border-radius:12px;display:grid;place-items:center;
-  background:linear-gradient(135deg,var(--pt-accent),var(--pt-accent2));box-shadow:0 0 22px rgba(79,140,255,.45);}
-.pt-name{font-size:22px;font-weight:800;letter-spacing:.2px;color:#fff;}
-.pt-name em{font-style:normal;color:var(--pt-cyan);}
-.pt-tag{font-size:12.5px;color:var(--pt-muted);margin-top:2px;}
-.pt-badges{margin-left:auto;display:flex;gap:8px;}
-.pt-badge{font:600 11px/1 ui-monospace,'Cascadia Code',Consolas,monospace;color:var(--pt-cyan);border:1px solid rgba(34,211,238,.35);
-  background:rgba(34,211,238,.08);padding:6px 10px;border-radius:999px;}
-.pt-badge.v{color:var(--pt-accent2);border-color:rgba(139,123,255,.35);background:rgba(139,123,255,.08);}
-/* status banner */
-.status-banner{border:1px solid var(--pt-border);border-left:3px solid var(--pt-ok);border-radius:12px;
-  background:var(--pt-surface)!important;padding:10px 16px!important;margin-bottom:14px!important;}
-.status-banner.warn{border-left-color:var(--pt-warn);}
-.status-banner .prose,.status-banner p{font-size:13px!important;color:var(--pt-muted)!important;}
-/* layout */
-.console{gap:16px!important;align-items:stretch!important;}
-.rail{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:16px!important;
-  padding:18px!important;gap:12px!important;box-shadow:0 8px 26px rgba(0,0,0,.3);}
-.rail-title{font:700 11px/1 ui-monospace,'Cascadia Code',Consolas,monospace;letter-spacing:.18em;color:var(--pt-muted);
-  text-transform:uppercase;margin-bottom:4px;display:flex;align-items:center;gap:8px;}
-.rail-title::after{content:"";flex:1;height:1px;background:var(--pt-border);}
-.rail .block{background:transparent!important;border:none!important;box-shadow:none!important;padding:0!important;}
-.rail label span,.rail .label{color:var(--pt-muted)!important;font-size:12px!important;font-weight:600!important;}
-.rail input,.rail select,.rail .wrap-inner{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;
-  color:var(--pt-text)!important;border-radius:10px!important;}
-.rail input:focus,.rail select:focus{border-color:var(--pt-accent)!important;box-shadow:0 0 0 3px rgba(79,140,255,.18)!important;}
-/* step buttons */
-.step-btn{border-radius:12px!important;font-weight:700!important;font-size:14px!important;padding:12px 16px!important;
-  border:1px solid var(--pt-border)!important;background:var(--pt-surface2)!important;color:var(--pt-text)!important;
-  transition:transform .12s ease,box-shadow .12s ease,border-color .12s ease!important;text-align:left!important;}
-.step-btn:hover{transform:translateY(-1px);border-color:var(--pt-accent)!important;box-shadow:0 6px 18px rgba(79,140,255,.25)!important;}
-.step-1{background:linear-gradient(120deg,var(--pt-accent),#3b6fe0)!important;border:none!important;color:#fff!important;
-  box-shadow:0 6px 20px rgba(79,140,255,.35)!important;}
-.step-2{border-color:rgba(34,211,238,.4)!important;color:var(--pt-cyan)!important;}
-.step-3{border-color:rgba(139,123,255,.4)!important;color:var(--pt-accent2)!important;}
-/* stage + panels */
-.stage-col{gap:14px!important;}
-.stage{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:16px!important;
-  padding:14px!important;box-shadow:0 8px 26px rgba(0,0,0,.3);}
-.stage iframe{border:1px solid var(--pt-border)!important;border-radius:12px!important;background:#0d1119!important;}
-.panel{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:14px!important;
-  padding:14px 18px!important;box-shadow:0 6px 20px rgba(0,0,0,.25);}
-.panel .prose h2{font-size:16px!important;color:#fff!important;border-bottom:1px solid var(--pt-border);padding-bottom:8px;}
-.panel .prose,.panel p,.panel li{color:var(--pt-text)!important;font-size:13.5px!important;}
-.panel code,.prose code{font-family:ui-monospace,'Cascadia Code',Consolas,monospace!important;background:var(--pt-surface2)!important;
-  color:var(--pt-cyan)!important;border:1px solid var(--pt-border);border-radius:6px;padding:1px 6px;font-size:12px!important;}
-.prose table{border-collapse:collapse!important;width:100%;}
-.prose th{background:var(--pt-surface2)!important;color:var(--pt-muted)!important;font:600 12px ui-monospace,'Cascadia Code',Consolas,monospace!important;
-  border:1px solid var(--pt-border)!important;padding:7px 10px!important;text-align:left;}
-.prose td{border:1px solid var(--pt-border)!important;padding:7px 10px!important;color:var(--pt-text)!important;font-size:12.5px!important;}
-.prose pre{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;border-radius:10px!important;}
-.prose pre code{color:var(--pt-text)!important;border:none;background:transparent!important;}
-/* tabs */
-.console-tabs .tab-nav{border-bottom:1px solid var(--pt-border)!important;gap:4px!important;margin-bottom:14px!important;}
-.console-tabs .tab-nav button{background:transparent!important;border:none!important;border-bottom:2px solid transparent!important;
-  color:var(--pt-muted)!important;font-weight:600!important;font-size:13.5px!important;padding:10px 16px!important;border-radius:0!important;}
-.console-tabs .tab-nav button.selected{color:var(--pt-cyan)!important;border-bottom-color:var(--pt-cyan)!important;
-  background:linear-gradient(180deg,transparent,rgba(34,211,238,.07))!important;}
-.tabitem{background:transparent!important;border:none!important;padding:0!important;}
-/* textareas / json */
-textarea,.code-json{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;color:var(--pt-text)!important;
-  border-radius:10px!important;font-family:ui-monospace,'Cascadia Code',Consolas,monospace!important;font-size:12.5px!important;}
-/* scrollbars */
-*::-webkit-scrollbar{width:10px;height:10px;}
-*::-webkit-scrollbar-track{background:var(--pt-bg);}
-*::-webkit-scrollbar-thumb{background:var(--pt-border);border-radius:8px;border:2px solid var(--pt-bg);}
-*::-webkit-scrollbar-thumb:hover{background:var(--pt-accent);}
-.evidence{margin-top:16px!important;}
-/* 窄屏封存证据宽表在 prose 容器内横滚（表格保持 table 布局），不撑破页面。 */
-.evidence .prose{overflow-x:auto;}
-/* 窄屏：约束容器/列的 min-content，宽内容内部横滚或纵排，页面不横向溢出。 */
-@media (max-width:640px){
-  .wrap,.contain,.column,.rail,.stage-col,.block,.form{min-width:0!important;}
-  /* 滚动容器切断 min-content 向上传播，外壳（fit-content）才肯缩到视口宽。 */
-  .prose{overflow-x:auto!important;}
-  /* 宽表改固定布局＋单元格换行，min-content 不再撑破窄屏。 */
-  .evidence table{table-layout:fixed!important;width:100%!important;}
-  .evidence td,.evidence th{word-break:break-all!important;white-space:normal!important;}
-  .console{flex-direction:column!important;}
-  .rail,.stage-col{width:100%!important;flex:0 0 auto!important;}
-  .pt-header{flex-wrap:wrap!important;gap:10px!important;}
-  .pt-badges{margin-left:0!important;flex-wrap:wrap!important;}
-  .pt-hero{flex-wrap:wrap!important;}
-  .pt-guide-steps{flex-direction:column!important;}
-  .pt-gstep{min-width:0!important;width:100%!important;}
-  .rail input,.rail select,.rail .wrap-inner{min-width:0!important;max-width:100%!important;}
-  .console-tabs .tab-nav{flex-wrap:wrap!important;}
-}
-.pt-footer{margin-top:22px;text-align:center;color:var(--pt-muted);font:500 12px ui-monospace,'Cascadia Code',Consolas,monospace;}
-/* 强制深色：Gradio 残留浅色的标签 pill / 文件组件 / 上传区 */
-.label,label>span,.block-label,.file-preview label,.upload-container .label{background:transparent!important;color:var(--pt-muted)!important;border:none!important;}
-[class*="label"]{background:transparent!important;background-color:transparent!important;background-image:none!important;color:var(--pt-muted)!important;border:none!important;box-shadow:none!important;}
-[class*="label"] *{color:var(--pt-muted)!important;background:transparent!important;}
-.block-label,.gradio-container label>span,span[data-testid="block-label"],.form .label{
-  background:transparent!important;background-color:transparent!important;background-image:none!important;
-  color:var(--pt-muted)!important;border:none!important;box-shadow:none!important;padding:0!important;}
-.file-preview,.file-preview table,.file-preview td,.file-preview tr,.file-preview tbody,.upload-container,.file-upload{background:var(--pt-surface2)!important;color:var(--pt-text)!important;border-color:var(--pt-border)!important;}
-.file-preview a,.file-name,.file-preview .file-name{color:var(--pt-cyan)!important;}
-.file-preview .file-size,.file-preview td{color:var(--pt-muted)!important;}
-.file-preview svg,.upload-container svg{fill:var(--pt-muted)!important;color:var(--pt-muted)!important;}
-.selected,.tab-nav button.selected{color:var(--pt-cyan)!important;}
-/* empty-state pipeline */
-.pt-empty{padding:26px 22px;display:flex;flex-direction:column;gap:18px;min-height:340px;justify-content:center;}
-.pt-empty-title{font-size:18px;font-weight:800;color:#fff;text-align:center;}
-.pt-steps{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;}
-.pt-step{min-width:0;background:var(--pt-surface2);border:1px solid var(--pt-border);border-radius:12px;
-  padding:12px 12px;display:flex;flex-direction:column;gap:5px;transition:border-color .15s,transform .15s;}
-.pt-step:hover{border-color:var(--pt-accent);transform:translateY(-2px);}
-.pt-step-n{font:700 11px ui-monospace,monospace;color:var(--pt-cyan);border:1px solid rgba(34,211,238,.35);
-  width:20px;height:20px;border-radius:6px;display:grid;place-items:center;}
-.pt-step-t{font-weight:700;color:var(--pt-text);font-size:14px;}
-.pt-step-d{color:var(--pt-muted);font-size:11.5px;}
-.pt-step-arrow{display:none;}
-@media (max-width:640px){.pt-steps{grid-template-columns:repeat(2,1fr);}}
-.pt-empty-hint{color:var(--pt-muted);font-size:13px;}
-.pt-empty-hint b{color:var(--pt-accent);}
-/* hero：利益先行的白话开场（借鉴研伴 Hero） */
-.pt-hero{display:flex;gap:20px;align-items:center;padding:22px 24px;margin-bottom:14px;
-  background:linear-gradient(120deg,rgba(79,140,255,.13),rgba(139,123,255,.09) 58%,rgba(34,211,238,.06));
-  border:1px solid var(--pt-border);border-radius:18px;box-shadow:0 8px 30px rgba(0,0,0,.3);}
-.pt-mascot{flex:0 0 auto;width:88px;height:88px;display:grid;place-items:center;
-  background:radial-gradient(circle at 50% 38%,rgba(79,140,255,.28),rgba(18,22,31,.55));
-  border:1px solid var(--pt-border);border-radius:22px;}
-.pt-hero-body{min-width:0;}
-.pt-hero-title{font-size:25px;font-weight:800;line-height:1.32;color:#fff;}
-.pt-hero-title em{font-style:normal;color:var(--pt-cyan);}
-.pt-hero-sub{margin-top:8px;font-size:14px;line-height:1.75;color:var(--pt-muted);max-width:820px;}
-.pt-hero-sub b{color:var(--pt-cyan);font-weight:700;}
-.pt-hero-chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:13px;}
-.pt-chip{font-size:12.5px;color:var(--pt-text);background:var(--pt-surface2);border:1px solid var(--pt-border);
-  padding:6px 12px;border-radius:999px;}
-/* 三步上手引导 */
-.pt-guide{margin-bottom:14px;padding:16px 20px;background:var(--pt-surface)!important;border:1px solid var(--pt-border);border-radius:16px;}
-.pt-guide-title{font:700 12px ui-monospace,'Cascadia Code',Consolas,monospace;letter-spacing:.16em;color:var(--pt-cyan);
-  text-transform:uppercase;margin-bottom:12px;}
-.pt-guide-steps{display:flex;gap:12px;flex-wrap:wrap;}
-.pt-gstep{flex:1;min-width:230px;display:flex;gap:12px;align-items:flex-start;background:var(--pt-surface2);
-  border:1px solid var(--pt-border);border-radius:12px;padding:12px 14px;transition:border-color .15s,transform .15s;}
-.pt-gstep:hover{border-color:var(--pt-accent);transform:translateY(-2px);}
-.pt-gn{flex:0 0 auto;width:26px;height:26px;border-radius:8px;display:grid;place-items:center;font-weight:800;font-size:13px;color:#fff;
-  background:linear-gradient(135deg,var(--pt-accent),var(--pt-accent2));}
-.pt-gstep b{display:block;color:var(--pt-text);font-size:13.5px;margin-bottom:3px;}
-.pt-gstep span{color:var(--pt-muted);font-size:12px;line-height:1.55;}
-/* 一键演示预设 */
-.preset-btn{border-radius:10px!important;font-size:12.5px!important;font-weight:600!important;text-align:left!important;
-  padding:9px 12px!important;border:1px dashed rgba(34,211,238,.4)!important;background:rgba(34,211,238,.06)!important;
-  color:var(--pt-text)!important;transition:border-color .12s,background .12s,transform .12s!important;}
-.preset-btn:hover{border-color:var(--pt-cyan)!important;background:rgba(34,211,238,.14)!important;transform:translateY(-1px);}
-.preset-hint,.preset-hint p{font-size:12px!important;color:var(--pt-muted)!important;line-height:1.6!important;}
-.preset-hint b{color:var(--pt-cyan)!important;}
-.rail .info{color:var(--pt-muted)!important;font-size:11px!important;line-height:1.5!important;opacity:.9;}
-/* 空态吉祥物 + 引导语 */
-.pt-empty-mascot{display:flex;justify-content:center;margin-bottom:2px;}
-.pt-empty-lead{color:var(--pt-text);font-size:14px;line-height:1.75;text-align:center;max-width:660px;margin:0 auto;}
-/* motion */
-@keyframes pt-rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
-@keyframes pt-drift{0%{transform:translate3d(0,0,0) scale(1)}50%{transform:translate3d(2%,1%,0) scale(1.05)}100%{transform:translate3d(0,0,0) scale(1)}}
-@keyframes pt-pulse{0%,100%{box-shadow:0 0 18px rgba(79,140,255,.40)}50%{box-shadow:0 0 30px rgba(34,211,238,.65)}}
-@keyframes pt-blink{0%,100%{opacity:1}50%{opacity:.35}}
-.gradio-container::before{animation:pt-drift 26s ease-in-out infinite;}
-.pt-header{animation:pt-rise .5s ease both;}
-.pt-hero{animation:pt-rise .5s .05s ease both;}
-.pt-guide{animation:pt-rise .5s .1s ease both;}
-.status-banner{animation:pt-rise .5s .08s ease both;}
-.rail{animation:pt-rise .55s .14s ease both;}
-.stage-col{animation:pt-rise .55s .2s ease both;}
-.console-tabs{animation:pt-rise .55s .26s ease both;}
-.evidence{animation:pt-rise .6s .32s ease both;}
-.pt-logo{animation:pt-pulse 3.2s ease-in-out infinite;}
-.pt-badge::before{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--pt-ok);
-  margin-right:6px;animation:pt-blink 2s ease-in-out infinite;}
-.step-btn:active{transform:translateY(0) scale(.985);}
-.panel{transition:border-color .15s ease,box-shadow .15s ease;}
-.panel:hover{border-color:#33405a!important;box-shadow:0 8px 26px rgba(0,0,0,.4)!important;}
-@media (prefers-reduced-motion: reduce){
-  .gradio-container::before,.pt-logo,.pt-badge::before{animation:none!important;}
-  .pt-header,.pt-hero,.pt-guide,.status-banner,.rail,.stage-col,.console-tabs,.evidence{animation:none!important;}
-}
-"""
-
-_MOBILE_HEAD = """<style>
-/* light-dom 外壳不受 Blocks(css=) 的 shadow 作用域管辖，窄屏宽度须在这里约束。 */
-@media (max-width:640px){
-  .gradio-container{width:100vw!important;max-width:100vw!important;min-width:0!important;}
-  .main.fillable{width:100%!important;max-width:100%!important;min-width:0!important;}
-}
-</style>"""
-
-_HEADER = """
-<div class="pt-header">
-  <div class="pt-logo"><svg width="26" height="26" viewBox="0 0 24 24" fill="none">
-    <path d="M6 4l12 8-12 8V4z" fill="#fff" opacity=".95"/>
-    <circle cx="18.5" cy="5.5" r="2.4" fill="#22d3ee"/></svg></div>
-  <div class="pt-brand"><div class="pt-name">Play<em>Test</em></div>
-    <div class="pt-tag">AI 试玩员 · 自动玩游戏 · 找 bug · 可复现 · 给补丁</div></div>
-  <div class="pt-badges"><span class="pt-badge">GSPP v0.1</span><span class="pt-badge v">可复现验证</span><span class="pt-badge">MIT</span></div>
-</div>
-"""
-
-
-def _mascot(size: int) -> str:
-    """友好的试玩员机器人（借鉴研伴 Owl 吉祥物：让冷工具有一张脸）。"""
-    return (
-        f'<svg width="{size}" height="{size}" viewBox="0 0 64 64" fill="none" aria-hidden="true">'
-        '<line x1="32" y1="20" x2="32" y2="12" stroke="#8b7bff" stroke-width="2.5"/>'
-        '<circle cx="32" cy="10" r="3" fill="#8b7bff"/>'
-        '<rect x="9" y="30" width="5" height="12" rx="2.5" fill="#4f8cff"/>'
-        '<rect x="50" y="30" width="5" height="12" rx="2.5" fill="#4f8cff"/>'
-        '<rect x="14" y="20" width="36" height="30" rx="9" fill="#1b2333" stroke="#4f8cff" stroke-width="2"/>'
-        '<circle cx="25" cy="33" r="4.5" fill="#22d3ee"/><circle cx="39" cy="33" r="4.5" fill="#22d3ee"/>'
-        '<circle cx="26.5" cy="31.5" r="1.5" fill="#fff"/><circle cx="40.5" cy="31.5" r="1.5" fill="#fff"/>'
-        '<path d="M25 42 q7 5 14 0" stroke="#34d399" stroke-width="2.5" fill="none" stroke-linecap="round"/></svg>'
-    )
-
-
-_CREATOR_HERO = """
-<div class="pt-hero">
-  <div class="pt-mascot">""" + _mascot(64) + """</div>
-  <div class="pt-hero-body">
-    <div class="pt-hero-title">上传你的游戏，<em>AI 帮你体检＋出优化方案</em></div>
-    <div class="pt-hero-sub">AI 会自己玩一遍你的游戏、读懂它的代码，给一份<b>人话体检报告</b>：
-      哪里有报错崩溃（可复现修复）、哪里能改进（玩法/平衡/UX/代码）。先拿下面的精品演示试试。</div>
-    <div class="pt-hero-chips">
-      <span class="pt-chip">🎮 真实精品演示 · 2048</span>
-      <span class="pt-chip">📋 人话体检报告</span>
-      <span class="pt-chip">💡 优化建议 · 引用代码</span>
-      <span class="pt-chip">🔧 报错可复现修复</span>
-    </div>
-  </div>
-</div>
-"""
-
-_GUIDE = """
-<div class="pt-guide">
-  <div class="pt-guide-title">三步上手 · 跟着点就行</div>
-  <div class="pt-guide-steps">
-    <div class="pt-gstep"><span class="pt-gn">1</span><div><b>点「① 开始试玩」</b><span>AI 自动玩游戏、找出藏着的 bug，画面和「人话版」结论实时出现在右边。</span></div></div>
-    <div class="pt-gstep"><span class="pt-gn">2</span><div><b>点「② 一键复现」</b><span>证明这个 bug 不是偶然：新开一个浏览器重跑，逐帧一模一样。</span></div></div>
-    <div class="pt-gstep"><span class="pt-gn">3</span><div><b>点「③ 自动修复」</b><span>给出修复补丁并验证「红转绿」，还会检查别处没被改坏。</span></div></div>
-  </div>
-</div>
-"""
-
-_EMPTY_STATE = """
-<div class="pt-empty">
-  <div class="pt-empty-mascot">""" + _mascot(56) + """</div>
-  <div class="pt-empty-title">准备好了吗？点左边的 ① 开始试玩</div>
-  <div class="pt-empty-lead">AI 会自己打开游戏、自己玩、自己找 bug。游戏画面和「人话版」结论会出现在这里。<br>
-    不知道选什么？点左侧任一「一键演示」，再点 <b>① 开始试玩</b> 就能看效果。</div>
-  <div class="pt-steps">
-    <div class="pt-step"><span class="pt-step-n">1</span><span class="pt-step-t">读状态</span><span class="pt-step-d">看懂游戏现在的样子</span></div>
-    <div class="pt-step-arrow">→</div>
-    <div class="pt-step"><span class="pt-step-n">2</span><span class="pt-step-t">定动作</span><span class="pt-step-d">决定下一步按什么</span></div>
-    <div class="pt-step-arrow">→</div>
-    <div class="pt-step"><span class="pt-step-n">3</span><span class="pt-step-t">判缺陷</span><span class="pt-step-d">判断有没有 bug</span></div>
-    <div class="pt-step-arrow">→</div>
-    <div class="pt-step"><span class="pt-step-n">4</span><span class="pt-step-t">复现</span><span class="pt-step-d">证明谁都能重现</span></div>
-    <div class="pt-step-arrow">→</div>
-    <div class="pt-step"><span class="pt-step-n">5</span><span class="pt-step-t">修复</span><span class="pt-step-d">给出修复补丁</span></div>
-    <div class="pt-step-arrow">→</div>
-    <div class="pt-step"><span class="pt-step-n">6</span><span class="pt-step-t">回归</span><span class="pt-step-d">确认别处没改坏</span></div>
-  </div>
-  <div class="pt-empty-hint">这是 AI 试玩员的完整流水线：从「看懂游戏」到「修好并回归」，全程自动、全程可解释。</div>
-</div>
-"""
-
-
-def _theme() -> gr.themes.Base:
-    # 用内置 Soft() 作基底（其字体为安全的内置 Font 对象，避免自定义字符串 font
-    # 触发 Gradio6 launch() is_custom_theme 比较崩溃，也不引外部 Google Fonts）。
-    return gr.themes.Soft().set(
-        body_background_fill="#0b0e14", body_text_color="#e7eaf2",
-        block_background_fill="#12161f", block_border_color="#242c3d", block_label_text_color="#8f97ab",
-        block_label_background_fill="transparent", block_label_border_color="transparent",
-        block_label_shadow="none", block_title_text_color="#e7eaf2", border_color_primary="#242c3d", border_color_accent="#4f8cff",
-        button_primary_background_fill="#4f8cff", button_primary_text_color="#ffffff",
-        button_secondary_background_fill="#171c28", button_secondary_text_color="#e7eaf2",
-        input_background_fill="#171c28", input_border_color="#242c3d", input_placeholder_color="#8f97ab",
-        background_fill_primary="#0b0e14", background_fill_secondary="#12161f",
-        color_accent_soft="#171c28", shadow_spread="0px",
-    )
-
-
-def _analyze_dir(gdir: pathlib.Path) -> str:
-    from .analyze import analyze_game, render_report_md
-    src = gdir / "original" if (gdir / "original").exists() else gdir
-    index = gdir / "index.html"
-    if not index.exists():
-        return "❌ 找不到 index.html，请确认上传的是网页游戏（含 index.html）。"
-    url = index.resolve().as_uri()
-    if not _BROWSER_SLOT.acquire(timeout=90):
-        return "⏳ 前面还有任务在跑（2 vCPU 只允许一个浏览器），请稍后重试。"
-    try:
-        ep = _pw(run_episode, url, 20261105,
-                 POLICIES["curiosity"](seed=20261105), max_steps=20)
-    finally:
-        _BROWSER_SLOT.release()
-    if ep.error:
-        # 真实游戏可能含跳转外链/重载，试玩中断时仍基于代码阅读出报告（诚实标注，不伪装实跑）。
-        report = analyze_game(src, None, _client)
-        return render_report_md(report) + f"\n\n> ⚠️ 试玩中断（`{ep.error}`），以上建议基于代码阅读。"
-    return render_report_md(analyze_game(src, ep, _client))
-
-
-def do_analyze(game: str) -> str:
-    return _analyze_dir(GAMES_DIR / game)
-
-
-def _url_is_public(u: str) -> bool:
-    """SSRF 防护：解析主机所有地址，任一为内网/回环/链路本地/保留/组播即拒。
-    注：仅防直接内网地址；DNS rebinding 需固定解析 IP，超出本工具范围（已记限制）。"""
-    import ipaddress
-    import socket
-    from urllib.parse import urlparse
-    host = urlparse(u).hostname
-    if not host:
-        return False
-    try:
-        infos = socket.getaddrinfo(host, None)
-    except OSError:
-        return False
-    for info in infos:
-        ip = ipaddress.ip_address(info[4][0])
-        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
-            return False
-    return True
-
-
-def do_analyze_upload(file, url) -> str:
-    import os
-    import shutil
-    import urllib.request
-    import uuid
-    import zipfile
-    up = WORK / "uploads" / uuid.uuid4().hex[:8]
-    up.mkdir(parents=True, exist_ok=True)
-    if file is not None:
-        fp = pathlib.Path(file)
-        if fp.suffix.lower() == ".zip":
-            with zipfile.ZipFile(fp) as z:
-                base = up.resolve()
-                total = 0
-                for info in z.infolist():
-                    dest = (up / info.filename).resolve()
-                    if os.path.commonpath([str(base), str(dest)]) != str(base):
-                        return "❌ zip 含越界路径，已拒绝。"
-                    total += info.file_size
-                    if total > 20_000_000:
-                        return "❌ zip 解压后超过 20MB，已拒绝。"
-                z.extractall(up)
-        else:
-            if fp.stat().st_size > 5_000_000:
-                return "❌ HTML 文件超过 5MB，已拒绝。"
-            shutil.copy(fp, up / "index.html")
-    elif url and url.strip():
-        u = url.strip()
-        if not u.startswith(("http://", "https://")):
-            return "❌ URL 须以 http:// 或 https:// 开头。"
-        if not _url_is_public(u):
-            return "❌ URL 指向内网/回环/保留地址，已拒绝（仅支持公网游戏）。"
-        try:
-            req = urllib.request.Request(u, headers={"User-Agent": "PlayTest-Analyzer"})
-            with urllib.request.urlopen(req, timeout=20) as r:
-                html = r.read(2_000_001)
-            if len(html) > 2_000_000:
-                return "❌ 页面超过 2MB，已拒绝。"
-            (up / "index.html").write_bytes(html)
-        except Exception as exc:
-            return f"❌ 抓取 URL 失败：`{exc}`"
-    else:
-        return "请上传游戏 HTML/zip，或填写游戏 URL。"
-    if not (up / "index.html").exists():
-        found = sorted(up.rglob("index.html"))
-        if found:
-            return _analyze_dir(found[0].parent)
-        return "❌ 上传内容里找不到 index.html。"
-    return _analyze_dir(up)
-
-
-def build() -> gr.Blocks:
-    names = game_names()
-    arms = [(lbl, val) for lst in ARMS.values() for (lbl, val) in lst]
-
-    with gr.Blocks(title="PlayTest · AI 试玩员", head=_MOBILE_HEAD) as demo:
-        gr.HTML(_HEADER)
-        gr.HTML(_CREATOR_HERO)
-        llm_banner = gr.Markdown(_llm_banner(), elem_classes=["status-banner"])
-        with gr.Row(elem_classes=["console"]):
-            with gr.Column(scale=1, elem_classes=["rail"]):
-                gr.HTML("<div class='rail-title'>AI 体检 · 选个游戏</div>")
-                analysis_game = gr.Dropdown(["2048"] + [g for g in names if g != "2048"],
-                                            value="2048", label="分析的游戏",
-                                            info="选一个游戏让 AI 试玩＋读码分析。2048 是 MIT 精品演示，零接入即可分析。")
-                analyze_btn = gr.Button("🔍 AI 试玩分析", variant="primary", elem_classes=["step-btn", "step-1"])
-                gr.HTML("<div class='rail-title'>上传你的游戏 · 开发中也可以</div>")
-                upload_file = gr.File(label="游戏 HTML 或 zip", file_types=[".html", ".zip"],
-                                      file_count="single")
-                upload_url = gr.Textbox(label="或游戏 URL", placeholder="https://你的游戏地址")
-                upload_btn = gr.Button("📤 上传并分析", elem_classes=["step-btn", "step-2"])
-            with gr.Column(scale=3, elem_classes=["stage-col"]):
-                analysis_report = gr.Markdown(
-                    "点左边 **🔍 AI 试玩分析**，AI 会玩一遍＋读码，给出人话体检报告（优化建议＋报错修复）。",
-                    elem_classes=["panel"])
-        gr.HTML("<div class='rail-title' style='margin:20px 0 10px'>开发者模式 · 完整复现闭环</div>")
-        gr.HTML(_GUIDE)
-        with gr.Row(elem_classes=["console"]):
-            with gr.Column(scale=1, elem_classes=["rail"]):
-                gr.HTML("<div class='rail-title'>一键演示 · 点一下选好场景</div>")
-                preset_hint = gr.Markdown("不知道选什么？点下面任一演示，再点 **① 开始试玩**。",
-                                          elem_classes=["preset-hint"])
-                preset_btns = []
-                for label, g, a, p, s, hint in _PRESETS:
-                    preset_btns.append((gr.Button(label, elem_classes=["preset-btn"]), (g, a, p, s, hint)))
-                gr.HTML("<div class='rail-title'>自定义 · 控制台</div>")
-                game = gr.Dropdown(names, value=names[0] if names else None, label="夹具游戏",
-                                   info="选一个要体检的小游戏（内置演示游戏，都是真实可玩的网页游戏）。")
-                arm = gr.Dropdown(arms, value="?maxgap=6", label="缺陷臂",
-                                  info="要不要故意埋个 bug 来演示？「有缺陷臂」=已埋 bug，看 AI 能否找出；「干净臂」=正常游戏，AI 应报告没问题。")
-                policy = gr.Dropdown(sorted(POLICIES), value="curiosity", label="策略",
-                                     info="AI 用什么思路玩：curiosity 好奇探索（推荐）· clue 按线索 · random 随机 · llm 靠大模型（需配置端点）。")
-                seed = gr.Number(value=20261105, precision=0, label="随机种子",
-                                 info="重玩编号：同一数字=同一种玩法可精确重放；换个数字=换种玩法再找。")
-                gr.HTML("<div class='rail-title'>三步闭环 · 跟着点</div>")
-                scan_btn = gr.Button("① 开始试玩", variant="primary", elem_classes=["step-btn", "step-1"])
-                replay_btn = gr.Button("② 一键复现", elem_classes=["step-btn", "step-2"])
-                fix_btn = gr.Button("③ 自动修复", elem_classes=["step-btn", "step-3"])
-            with gr.Column(scale=3, elem_classes=["stage-col"]):
-                embed = gr.HTML(_EMPTY_STATE, label="游戏画面", elem_classes=["stage"])
-                verdict = gr.Markdown("", elem_classes=["panel"])
-                with gr.Accordion("开发者细节（原始状态 / 决策流 / 技术披露）", open=False):
-                    state_tbl = gr.Markdown("", elem_classes=["panel"])
-                    stream = gr.Markdown("", elem_classes=["panel"])
-
-        with gr.Tabs(elem_classes=["console-tabs"]):
-            with gr.Tab("复现包"):
-                pack_state = gr.State(None)
-                pack_out = gr.File(label="下载的复现包")
-                paste = gr.Textbox(label="或粘贴一份复现包 JSON", lines=6, placeholder='{ "schema": "gspp/repro/1", ... }')
-                replay_md = gr.Markdown("", elem_classes=["panel"])
-                replay_json = gr.JSON(label="verification")
-            with gr.Tab("修复补丁"):
-                gr.Markdown(
-                    "配了推理端点时补丁由模型生成；**没配时由这里人工提供**，"
-                    "此时界面会明确标注『补丁来自人工』，不会把人的成绩记到模型头上。",
-                    elem_classes=["panel"])
-                old = gr.Textbox(label="old（必须逐字来自源码且全文只出现一次）", lines=3,
-                                 value="var gap = i === 0 ? 0 : 1 + Math.floor(Math.random() * G.maxGap);")
-                new = gr.Textbox(label="new", lines=3,
-                                 value="var gap = i === 0 ? 0 : 1 + Math.floor(Math.random() * Math.min(G.maxGap, G.reach));")
-                fix_md = gr.Markdown("", elem_classes=["panel"])
-                fix_json = gr.JSON(label="fix result")
-            with gr.Tab("基准与判据"):
-                gr.Markdown(
-                    "## 用大白话讲，AI 能找出这 5 类问题\n\n"
-                    "| 问题 | 通俗解释 | 专业代号 |\n|---|---|---|\n"
-                    "| 崩溃 | 游戏直接报错 / 闪退 | `crash` |\n"
-                    "| 违反规则 | 违反了游戏自己声明的规则（如血量变负） | `invariant_violation` |\n"
-                    "| 卡死 | 赢不了也死不掉，像走进死胡同 | `softlock` |\n"
-                    "| 赢不了 | 能到的结局全是失败，努力也没用 | `unwinnable` |\n"
-                    "| 按钮没反应 | 看着能点、点了没反应，功能没接上 | `ui_dead_end` |\n\n"
-                    "下面是给开发者看的精确判据（普通用户可跳过）。\n\n"
-                    "## 缺陷分类\n\n"
-                    "| kind | 判据 | 需要声明 |\n|---|---|---|\n"
-                    "| `crash` | 未捕获异常 / 页面错误上升 | — |\n"
-                    "| `invariant_violation` | 作者声明的不变量被违反 | `invariants()` |\n"
-                    "| `softlock` | horizon 内到不了任何终局：赢不了也死不掉 | `snapshot/restore` + `key` |\n"
-                    "| `unwinnable` | 可达终局全为失败 | 同上 |\n"
-                    "| `ui_dead_end` | 控件可见可点，派发后指纹不变（含 40 帧二次确认），且整条 click 链上量不到监听器 | 兜底模式 |\n\n"
-                    "🔴 探测被 horizon 或预算截断时**只报『该深度内未找到』，不断言『不存在赢的路径』**。\n\n"
-                    "## 完整跑法\n"
-                    "```bash\npython -m playtest.cli scan games/maze-exit --seeds 20261105\n"
-                    "python -m playtest.cli replay out/scan/<pack>.json   # 不可复现则退出码 1，可进 CI\n"
-                    "python -m benchmark.run                              # 两臂对照的基准表\n```",
-                    elem_classes=["panel"])
-                gr.Markdown(_llm_banner(), elem_classes=["status-banner"])
-            with gr.Tab("接入与限制"):
-                gr.Markdown(
-                    "## 接入：两种模式\n\n"
-                    "**注册模式（实测中位数 29 行）** —— 高保真：\n"
-                    "```js\nwindow.__GSPP__.register({\n"
-                    "  meta: { id: 'my-game', ticksPerAction: 6 },\n"
-                    "  reset: () => newGame(),\n"
-                    "  read:  () => ({ level: G.level, score: G.score, hp: G.hp }),\n"
-                    "  actions: () => [{ name: 'jump' }, { name: 'wait' }],\n"
-                    "  apply: (a) => a.name === 'jump' && tryJump(),\n"
-                    "  isOver: (s) => s.hp <= 0 || s.won, isWin: (s) => !!s.won,\n"
-                    "  key: (s) => ({ level: s.level, hp: s.hp }),   // 状态等价投影\n"
-                    "  snapshot: () => G.serialize(), restore: (st) => G.loadFrom(st)\n});\n```\n\n"
-                    "注册块行数**已实测**：11–48 行（中位数 29），非空非注释 11–44 行；"
-                    "现读 `python tools/adapter_linecount.py`（限定词不算测量，旧稿那句「约 20」已撤）。\n\n"
-                    "**兜底模式（0 行）** —— 什么都没写的游戏自动降级："
-                    "从可见文本、按钮 disabled 集合、输入框值、canvas 降采样像素指纹推断状态；"
-                    "从可交互元素 + 常用键集推断动作。本仓库 `games/clicker-quest/` 一行协议都没接，"
-                    "工具照样能发现那个没有 handler 的按钮并产出可回放复现包。\n\n"
-                    "## 已知限制（诚实清单）\n"
-                    "1. 虚拟时钟把时间量化到帧栅格 ⇒ 依赖真实墙钟做手感的（节拍、连招窗口）保真度下降。\n"
-                    "2. `crypto.getRandomValues` 不受种子控制 ⇒ 用它随机的游戏**不可复现**，工具会明说。\n"
-                    "3. WebGL canvas 像素指纹跨 GPU 未必逐位一致 ⇒ 兜底模式跨机复现强度弱于注册模式。\n"
-                    "4. 可达性探测受 horizon/预算限制；截断时不下强结论。\n"
-                    "5. 状态里带单调计数器又没声明 `key` 的游戏，探测会截断而非误判 —— 宁可不报也不乱报。\n"
-                    "6. iframe 内游戏需把 URL 指向内层 frame；跨域 iframe 不支持。",
-                    elem_classes=["panel"])
-        gr.Markdown(_static_evidence(), elem_classes=["panel", "evidence"])
-        gr.HTML("<div class='pt-footer'>PlayTest · 录屏不是证据，可复现才是 · MIT · evidence/corpus.json 现读</div>")
-
-        analyze_btn.click(do_analyze, [analysis_game], [analysis_report])
-        upload_btn.click(do_analyze_upload, [upload_file, upload_url], [analysis_report])
-        scan_btn.click(do_scan, [game, arm, policy, seed], [embed, verdict, state_tbl, stream, pack_state]) \
-            .then(lambda p: gr.update(value=p) if p else gr.update(), pack_state, pack_out)
-        replay_btn.click(do_replay, [pack_state, paste], [replay_md, replay_json])
-        fix_btn.click(do_fix, [game, pack_state, old, new], [fix_md, fix_json])
-        for btn, (g, a, p, s, hint) in preset_btns:
-            btn.click(lambda g=g, a=a, p=p, s=s, hint=hint: _apply_preset(g, a, p, s, hint),
-                      None, [game, arm, policy, seed, preset_hint])
-    return demo
-
-
-def launch(server_name: str = "0.0.0.0", server_port: int = 7860) -> None:
-    build().launch(server_name=server_name, server_port=server_port,
-                   theme=_theme(), css=_CSS, allowed_paths=[str(GAMES_DIR)])
+"""创空间 Web 界面。
+
+设计约束（不是审美选择，是平台限制逼出来的）：
+  · 创空间免费档 2 vCPU / 16 GB ⇒ 同时只允许一个浏览器实例，用信号量挡；
+  · 页面闲置会休眠 ⇒ 首屏不做任何重活，只列夹具；
+  · 评委只有几分钟 ⇒ 主路径就是三个按钮：试玩 → 复现 → 修复。
+
+🔴 一条诚实规矩：界面上任何"修复"都必须写明补丁来自模型还是人工。
+"""
+from __future__ import annotations
+
+import json
+import os
+import pathlib
+import sys
+import threading
+from concurrent.futures import ThreadPoolExecutor
+from typing import Any
+
+import gradio as gr
+
+from .agent import POLICIES, run_episode, verify_pack
+from .fixer import LLMProposer, ManualProposer, fix
+from .llm import LLMClient
+from .trace import PackValidationError, pack_id, save_pack, validate_pack
+from .upload import ZIP_LIMIT, UploadError, entry_point, fetch_public_html, run_upload_trial, stage_upload
+
+ROOT = pathlib.Path(__file__).resolve().parent.parent
+GAMES_DIR = ROOT / "games"
+WORK = ROOT / "out" / "ui"
+
+# 2 vCPU 上同时开两个 Chromium 会互相拖慢甚至超时；宁可排队。
+_BROWSER_SLOT = threading.Semaphore(1)
+
+# 🔴 Playwright 同步对象绑线程（实测：换线程复用直接 greenlet "Cannot switch to a different thread"），
+# 而 Gradio 每个事件都丢给一个新的 anyio worker 线程 —— 于是"第二次点击就崩"。
+# 所有碰浏览器的活都固定跑在这一条线程上，信号量继续管并发，这条线程管亲和。
+_PW_THREAD = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pw")
+
+
+def _pw(fn, /, *args, **kwargs):
+    return _PW_THREAD.submit(fn, *args, **kwargs).result()
+
+# 每个夹具的缺陷开关臂（与 benchmark/run.py 的 SUITE 保持同源）
+ARMS: dict[str, list[tuple[str, str]]] = {
+    "blocky-jump": [("有缺陷臂 maxgap=6", "?maxgap=6"), ("干净臂 maxgap=3", "?maxgap=3")],
+    "maze-exit": [("有缺陷臂 keywall", "?plant=keywall"), ("干净臂 none", "?plant=none")],
+    "clicker-quest": [("有缺陷臂 deadend", "?plant=deadend"), ("干净臂 none", "?plant=none")],
+    "vault-run": [("分辨力臂 sealed", "?plant=sealed"), ("干净臂 none", "?plant=none")],
+}
+
+_client = LLMClient()
+
+# 白话缺陷释义：把六类判据术语翻译成人话（界面结果区与「基准与判据」共用同一份）。
+_KIND_PLAIN: dict[str, str] = {
+    "crash": "游戏直接崩溃或报错弹出来了——就像 App 闪退。",
+    "invariant_violation": "游戏违反了它自己声明的规则（比如血量不该为负，却变成了负数）。",
+    "softlock": "卡死了：玩家既赢不了也死不掉，像走进一条永远出不去的死胡同。",
+    "unwinnable": "怎么都赢不了：能到达的结局全是失败，再努力也没用。",
+    "ui_dead_end": "有个按钮看着能点、点了却毫无反应——功能根本没接上。",
+    "balance_break": "数值失衡：某个策略强得离谱或弱得没法玩，破坏了平衡。",
+}
+
+# 一键演示预设（借鉴研伴 EXAMPLE_CHIPS）：点一下选好场景，再点 ① 即可看 AI 找 bug。
+# (chip 文案, 游戏, 臂 value, 策略, 种子, 选好后提示)
+_PRESETS: list[tuple[str, str, str, str, int, str]] = [
+    ("🎮 跳跃游戏 · 藏了个过不去的坎", "blocky-jump", "?maxgap=6", "curiosity", 20261105,
+     "已选好「跳跃游戏」的有缺陷版本。点 **① 开始试玩**，看 AI 自己玩、自己发现那个跳不过去的坎。"),
+    ("🧩 迷宫 · 有堵拿不到钥匙的墙", "maze-exit", "?plant=keywall", "curiosity", 20261105,
+     "已选好「迷宫」的有缺陷版本。点 **① 开始试玩**，看 AI 怎么撞上那堵需要钥匙却拿不到的墙。"),
+    ("🖱️ 点击游戏 · 有个点了没反应的按钮", "clicker-quest", "?plant=deadend", "curiosity", 20261105,
+     "已选好「点击游戏」。点 **① 开始试玩**，看 AI 找出那个看着能点、实际没接功能的按钮。"),
+]
+
+
+def _apply_preset(game: str, arm: str, policy: str, seed: int, hint: str):
+    return (gr.update(value=game), gr.update(value=arm), gr.update(value=policy),
+            gr.update(value=seed), hint)
+
+
+def game_names() -> list[str]:
+    return sorted(p.parent.name for p in GAMES_DIR.glob("*/index.html"))
+
+
+def url_for(game: str, arm: str) -> str:
+    return (GAMES_DIR / game / "index.html").resolve().as_uri() + arm
+
+
+def web_url_for(game: str, arm: str) -> str:
+    abs_path = str((GAMES_DIR / game / "index.html").resolve())
+    return f"/gradio_api/file={abs_path}{arm}"
+
+
+def _arm_dict(arm: str) -> dict[str, str]:
+    out: dict[str, str] = {}
+    for part in arm.lstrip("?").split("&"):
+        if "=" in part:
+            k, v = part.split("=", 1)
+            out[k] = v
+    return out
+
+
+def embed(game: str, arm: str) -> str:
+    """把夹具内联进 iframe，而不是让它去请求一个文件 URL。
+
+    🔴 实测原因：`launch(allowed_paths=...)` 并没能放行 /gradio_api/file=，
+    浏览器拿到 403 ⇒ 演示页只剩一个空壳，而服务本身看起来完全正常。
+    这种"服务活着、内容全 403"的失败在本地点一下就能看见，在部署后才看见就晚了。
+
+    臂的开关改成随 HTML 一起注入（window.__GSPP_ARM__），
+    因为内联文档没有 query string 可用。
+    """
+    import html as _html
+
+    path = GAMES_DIR / game / "index.html"
+    raw = path.read_text(encoding="utf-8", errors="replace")
+    inject = (f"<script>window.__GSPP_ARM__={json.dumps(_arm_dict(arm))};"
+              # 🔴 预览这份内联副本时没有探针，游戏自己会喊
+              # "Cannot read properties of undefined (reading 'register')"（实测进了评委的控制台）。
+              # 给一个空实现把预览和检测隔开：预览只负责给人看，注册由服务端那个实例做。
+              "window.__GSPP__=window.__GSPP__||{register:function(){return {};}};</script>")
+    if "<head>" in raw:
+        raw = raw.replace("<head>", "<head>" + inject, 1)
+    else:
+        raw = inject + raw
+    return (f'<iframe srcdoc="{_html.escape(raw, quote=True)}" width="100%" height="380" '
+            f'style="border:1px solid #cbd5e1;border-radius:8px;background:#fff"></iframe>')
+
+
+def _state_table(data: Any) -> str:
+    if not isinstance(data, dict):
+        return "```\n" + str(data)[:600] + "\n```"
+    rows = "\n".join(f"| `{k}` | `{json.dumps(v, ensure_ascii=False)[:80]}` |" for k, v in data.items())
+    return "| 字段 | 值 |\n|---|---|\n" + rows
+
+
+def _decision_table(trace: dict[str, Any]) -> str:
+    ds = trace.get("decisions") or []
+    if not ds:
+        return "_（本次策略不产出决策理由，见下方统计）_"
+    body = "\n".join(
+        f"| {d.get('i')} | `{d.get('action')}` | {d.get('source')} | {str(d.get('reason'))[:70]} |"
+        for d in ds[-20:]
+    )
+    return "| # | 动作 | 来源 | 理由 |\n|---|---|---|---|\n" + body
+
+
+def _llm_banner() -> str:
+    if _client.cfg.available():
+        return f"✅ 推理端点可用 · 模型 `{_client.cfg.model}`"
+    return ("⚠️ **推理端点未配置** —— 当前 `llm` / `llm_memory` 两列实际等价于 `curiosity`。"
+            f"原因：{_client.cfg.reason_unavailable()}。"
+            "配上 `PLAYTEST_BASE_URL` / `PLAYTEST_API_KEY`（DGX Spark 上的 SGLang 或魔搭 API Inference）即为真 LLM 臂。")
+
+
+def _static_evidence() -> str:
+    path = ROOT / "evidence" / "corpus.json"
+    try:
+        corpus = json.loads(path.read_text(encoding="utf-8"))
+    except (OSError, json.JSONDecodeError) as exc:
+        return ("### 本地封存证据（不是本次实时运行）\n\n"
+                f"⚠️ 封存台账不可读：`{type(exc).__name__}`。这里不伪造缺陷或复现读数。")
+    rows = []
+    for game in corpus.get("games") or []:
+        confirmation = (game.get("author_confirmation") or {}).get("status") or "not_requested"
+        levels = "、".join(sorted({r.get("level", "未分级") for r in game.get("replays") or []})) or "无"
+        rows.append(
+            f"| {game.get('title') or game.get('id')} | {len(game.get('defects') or [])} 条缺陷 | "
+            f"{len(game.get('replays') or [])} 条复现记录 | `{levels}` | 作者确认：`{confirmation}` |"
+        )
+    body = ("\n".join(rows) if rows else "| 暂无 | 0 条缺陷 | 0 条复现记录 | — | — |")
+    # 撤回之后表里是「0 条缺陷」。不披露撤回，读者会把它读成「没测出东西」——
+    # 那是用省略造成的假印象。计数与指针都从台账现取，台账没有撤回块就不多说一句。
+    wd = corpus.get("withdrawal") or {}
+    disclosure = ""
+    if wd.get("ledger"):
+        disclosure = (
+            f"\n\n🔴 {wd.get('claims_withdrawn', 0)} 条已公开主张全部撤回"
+            "（复核判定为仪器假阳性，不是游戏缺陷）；逐枚成因、证据形态与仪器修复见 "
+            f"`{wd['ledger']}`。表内计数是撤回后的现读。"
+        )
+    return (
+        "### 本地封存证据（不是本次实时运行）\n\n"
+        "以下来自 `evidence/corpus.json` 的封存台账；它证明对应留档，不代表公开验收或作者确认。\n\n"
+        "| 外部作品 | 已留档发现 | 已留档回放 | 复现等级 | 证据边界 |\n|---|---:|---:|---|---|\n"
+        + body
+        + disclosure
+    )
+
+
+def do_scan(game: str, arm: str, policy: str, seed: float) -> tuple[str, str, str, str, str | None]:
+    if not _BROWSER_SLOT.acquire(timeout=90):
+        return ("⏳ 前面还有任务在跑（2 vCPU 只允许一个浏览器），请稍后重试。", "", "", "", None)
+    try:
+        url = url_for(game, arm)
+        cls = POLICIES[policy]
+        kw: dict[str, Any] = {"seed": int(seed)}
+        if policy in ("llm", "llm_memory"):
+            kw.update({"client": _client, "memory": policy == "llm_memory"})
+        res = _pw(run_episode, url, int(seed), cls(**kw), max_steps=40)
+
+        if res.error:
+            return f"❌ 运行出错：`{res.error}`", "", "", "", None
+
+        frame_html = embed(game, arm)
+
+        if not res.defect:
+            verdict = ("## 本局结论：**未开火** ✅\n\n"
+                       "> 💡 **人话版**：这一局 AI 没发现 bug。"
+                       + ("这是**干净臂**（正常游戏），没报错就是正确行为。" if arm.endswith("none") or "maxgap=3" in arm
+                          else "这一局没找到缺陷 —— 换个种子或换种策略再试。"))
+            return frame_html, verdict, _state_table(res.pack["initial_state"]["snapshot"] if res.pack else {}), \
+                f"步数 {res.steps} · 见到状态 {res.distinct_states} · 探测 {res.probes} 次 · {res.wall_ms} ms", None
+
+        d = res.defect
+        verdict = (
+            f"## 本局结论：**{d['kind']}** 🔴\n\n"
+            f"> 💡 **人话版**：{_KIND_PLAIN.get(d['kind'], 'AI 发现了一个问题。')}\n\n"
+            f"- 签名：`{d['signature']}`\n"
+            f"- 首次出现帧：`{d.get('first_seen_step')}`\n"
+            f"- 走到那里的动作数：`{len(res.pack['actions'])}`\n\n"
+            f"**判据说明**：{d.get('detail', {}).get('note', '')}\n\n"
+            "下一步点 **② 一键复现** —— 会**新开一个浏览器实例**，"
+            "用下面这份初始状态 + 种子 + 动作序列重跑，逐帧比状态哈希，证明这个 bug 谁都能重现。"
+        )
+        stream = (f"步数 {res.steps} · 状态 {res.distinct_states} · 探测 {res.probes} 次 · "
+                  f"{res.wall_ms} ms\n\n" + _decision_table(res.policy_trace or {}))
+        if res.render_note:
+            stream = f"{res.render_note}\n\n{stream}"
+
+        WORK.mkdir(parents=True, exist_ok=True)
+        path = save_pack(res.pack, WORK / "packs" / f"{game}-{int(seed)}-{pack_id(res.pack)}.json")
+        return frame_html, verdict, _state_table(d.get("detail", {}).get("state", {})), stream, str(path)
+    finally:
+        _BROWSER_SLOT.release()
+
+
+def _note_json(reason: str) -> str:
+    """🔴 gr.JSON 拿到空串会自己抛 "Invalid JSON string"（实测：评委不按顺序点就看见一屏红）。
+    所有"这一步没做"的分支都要回一份能渲染的 JSON。"""
+    return json.dumps({"skipped": True, "reason": reason}, ensure_ascii=False, indent=2)
+
+
+def do_replay(pack_path: str | None, pasted: str) -> tuple[str, str]:
+    src = pack_path if pack_path and pathlib.Path(pack_path).exists() else None
+    if not src and pasted.strip():
+        if len(pasted.encode("utf-8")) > 1_000_000:
+            return ("粘贴的复现包 JSON 超过 1MB，已拒绝。", _note_json("复现包 JSON 超过 1MB"))
+        WORK.mkdir(parents=True, exist_ok=True)
+        src = str(WORK / "pasted.json")
+        pathlib.Path(src).write_text(pasted, encoding="utf-8")
+    if not src:
+        return ("先跑一次试玩，或把复现包 JSON 贴进来。", _note_json("还没有复现包"))
+    try:
+        pack = json.loads(pathlib.Path(src).read_text(encoding="utf-8"))
+    except (OSError, json.JSONDecodeError) as exc:
+        return (f"复现包读不出来：`{exc}`", _note_json(f"复现包读不出来：{exc}"))
+    try:
+        validate_pack(pack)
+    except PackValidationError as exc:
+        return (f"复现包结构不完整：`{exc}`", _note_json(f"复现包结构不完整：{exc}"))
+
+    from urllib.parse import urlsplit
+    from urllib.request import url2pathname
+
+    try:
+        parsed = urlsplit(pack["game"]["url"])
+        if parsed.scheme != "file" or parsed.netloc not in {"", "localhost"}:
+            raise ValueError
+        target = pathlib.Path(url2pathname(parsed.path)).resolve()
+        if not target.is_relative_to(GAMES_DIR.resolve()) or not target.is_file():
+            raise ValueError
+    except (OSError, RuntimeError, ValueError):
+        return ("复现包 URL 不在演示游戏目录中，已拒绝；公开页面只回放随应用发布的游戏。",
+                _note_json("复现包 URL 不在演示游戏目录中"))
+
+    if not _BROWSER_SLOT.acquire(timeout=90):
+        return ("⏳ 浏览器槽位被占用，请稍后重试。", _note_json("浏览器槽位被占用"))
+    try:
+        v = _pw(verify_pack, pack["game"]["url"], pack)
+    finally:
+        _BROWSER_SLOT.release()
+
+    ok = v["replayed"]
+    if v.get("timed_out"):
+        head = (f"## 回放校验：**超时** ⏳\n\n"
+                f"回放超过 {v.get('timeout_seconds')} 秒预算，动作循环已停止；"
+                "初始化或单步调用可能超过该预算，这份记录未完成验证。\n\n")
+    elif ok:
+        head = "## 回放校验：**通过** ✅\n\n"
+    else:
+        head = "## 回放校验：**不一致** 🔴\n\n"
+    plain = ("> 💡 **人话版**：新开一个浏览器重跑，游戏逐帧走出一模一样的过程——"
+             "这个 bug 铁证如山，拿这份记录谁都能重现。\n\n" if ok else
+             "> 💡 **人话版**：这次重跑和原来对不上，这份记录不能当证据。\n\n")
+    detail = (
+        plain
+        + f"- 初始状态哈希一致：`{v['initial_hash_matched']}`\n"
+        f"- 动作帧哈希一致：`{v['steps_matched']}/{v['steps_total']}`\n"
+        f"- mismatch：`{json.dumps(v.get('mismatch'), ensure_ascii=False)[:200]}`\n\n"
+        + ("**含义**：任何人拿这份包（初始状态 + 种子 + 动作序列）重跑，"
+           "都会逐帧得到同一个状态序列。这就是赛题 C 要的『可复现』。\n\n"
+           "也可以把它丢进 CI：`playtest replay pack.json` 在不可复现时退出码为 1。"
+           if ok else "**含义**：这份包不能保证复现，不要把它当证据。")
+    )
+    return (head + detail, json.dumps(v, ensure_ascii=False, indent=2))
+
+
+def do_fix(game: str, pack_path: str | None, old: str, new: str) -> tuple[str, str]:
+    if not pack_path or not pathlib.Path(pack_path).exists():
+        return ("先跑一次试玩拿到复现包。", _note_json("还没有复现包"))
+    if not old or not new:
+        return ("补丁的 old / new 都不能为空 —— 空补丁永远不会改变判据。",
+                _note_json("补丁两端都不能为空"))
+
+    try:
+        pack = json.loads(pathlib.Path(pack_path).read_text(encoding="utf-8"))
+    except (OSError, json.JSONDecodeError) as exc:
+        return (f"复现包读不出来：`{exc}`", _note_json(f"复现包读不出来：{exc}"))
+    try:
+        validate_pack(pack)
+    except PackValidationError as exc:
+        return (f"复现包结构不完整：`{exc}`", _note_json(f"复现包结构不完整：{exc}"))
+
+    proposer_name = "manual"
+    proposer: Any = ManualProposer({"path": "index.html", "old": old, "new": new})
+    if _client.cfg.available():
+        proposer = LLMProposer(_client)
+        proposer_name = "llm"
+
+    if not _BROWSER_SLOT.acquire(timeout=120):
+        return ("⏳ 浏览器槽位被占用。", _note_json("浏览器槽位被占用"))
+    try:
+        res = _pw(fix, GAMES_DIR / game, pack, proposer, WORK / "fix")
+    finally:
+        _BROWSER_SLOT.release()
+
+    origin = "模型生成" if proposer_name == "llm" else "**人工提供**（本次只验证闭环机器，不代表模型的修复能力）"
+    plain = ("> 💡 **人话版**：补丁打上去后，原来那个 bug 消失了（红转绿），"
+             "而且换别的玩法重测也没把别处改坏。\n\n" if res.ok else
+             "> 💡 **人话版**：补丁打上去后 bug 还在（仍然红），需要再想办法。\n\n")
+    md = [
+        f"## 修复结果：{'红转绿 ✅' if res.ok else '仍然红 🔴'}",
+        plain,
+        f"- 补丁来源：{origin}",
+        f"- 修复前判据：`{(res.defect_before or {}).get('kind')}`",
+        f"- 修复后判据：`{(res.defect_after or {}).get('kind') if res.defect_after else '不再开火'}`",
+        f"- 回归（其余种子）：`{json.dumps(res.regression, ensure_ascii=False)}`",
+    ]
+    if res.patch:
+        md.append("\n**diff**\n```diff\n- " + str(res.patch.get("old", ""))[:400] +
+                  "\n+ " + str(res.patch.get("new", ""))[:400] + "\n```")
+    md.append("\n" + "\n".join(f"- 备注：{n}" for n in res.notes))
+    return ("\n".join(md), json.dumps(res.to_json(), ensure_ascii=False, indent=2))
+
+
+# ── 视觉系统：深色智能体控制台（借鉴 Claude / Qoder / DeepSeek 的控制台语言）──
+# 色板取自"深夜调试终端"：深海军蓝底 + 电蓝主色 + 紫罗兰次色 + 琥珀警示 + 绿成功 + 红危险。
+_CSS = """
+:root{
+  --pt-bg:#0b0e14; --pt-surface:#12161f; --pt-surface2:#171c28; --pt-border:#242c3d;
+  --pt-text:#e7eaf2; --pt-muted:#8f97ab; --pt-accent:#4f8cff; --pt-accent2:#8b7bff;
+  --pt-ok:#34d399; --pt-warn:#fbbf24; --pt-danger:#f87171; --pt-cyan:#22d3ee;
+}
+.gradio-container{max-width:1480px!important;margin:0 auto!important;padding:20px 26px 40px!important;
+  background:var(--pt-bg)!important;font-family:system-ui,-apple-system,'Segoe UI',sans-serif!important;color:var(--pt-text)!important;}
+.gradio-container::before{content:"";position:fixed;inset:0;pointer-events:none;z-index:0;
+  background:radial-gradient(900px 420px at 12% -8%,rgba(79,140,255,.14),transparent 60%),
+             radial-gradient(800px 400px at 88% -10%,rgba(139,123,255,.12),transparent 60%),
+             radial-gradient(700px 500px at 50% 110%,rgba(34,211,238,.06),transparent 60%);}
+.gradio-container>*{position:relative;z-index:1;}
+footer{display:none!important;}
+/* header */
+.pt-header{display:flex;align-items:center;gap:16px;padding:18px 22px;margin-bottom:14px;
+  background:linear-gradient(120deg,#141a29,#10141d 55%,#131a2b);border:1px solid var(--pt-border);
+  border-radius:16px;box-shadow:0 8px 30px rgba(0,0,0,.35);}
+.pt-logo{width:46px;height:46px;flex:0 0 auto;border-radius:12px;display:grid;place-items:center;
+  background:linear-gradient(135deg,var(--pt-accent),var(--pt-accent2));box-shadow:0 0 22px rgba(79,140,255,.45);}
+.pt-name{font-size:22px;font-weight:800;letter-spacing:.2px;color:#fff;}
+.pt-name em{font-style:normal;color:var(--pt-cyan);}
+.pt-tag{font-size:12.5px;color:var(--pt-muted);margin-top:2px;}
+.pt-badges{margin-left:auto;display:flex;gap:8px;}
+.pt-badge{font:600 11px/1 ui-monospace,'Cascadia Code',Consolas,monospace;color:var(--pt-cyan);border:1px solid rgba(34,211,238,.35);
+  background:rgba(34,211,238,.08);padding:6px 10px;border-radius:999px;}
+.pt-badge.v{color:var(--pt-accent2);border-color:rgba(139,123,255,.35);background:rgba(139,123,255,.08);}
+/* status banner */
+.status-banner{border:1px solid var(--pt-border);border-left:3px solid var(--pt-ok);border-radius:12px;
+  background:var(--pt-surface)!important;padding:10px 16px!important;margin-bottom:14px!important;}
+.status-banner.warn{border-left-color:var(--pt-warn);}
+.status-banner .prose,.status-banner p{font-size:13px!important;color:var(--pt-muted)!important;}
+/* layout */
+.console{gap:16px!important;align-items:stretch!important;}
+.rail{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:16px!important;
+  padding:18px!important;gap:12px!important;box-shadow:0 8px 26px rgba(0,0,0,.3);}
+.rail-title{font:700 11px/1 ui-monospace,'Cascadia Code',Consolas,monospace;letter-spacing:.18em;color:var(--pt-muted);
+  text-transform:uppercase;margin-bottom:4px;display:flex;align-items:center;gap:8px;}
+.rail-title::after{content:"";flex:1;height:1px;background:var(--pt-border);}
+.rail .block{background:transparent!important;border:none!important;box-shadow:none!important;padding:0!important;}
+.rail label span,.rail .label{color:var(--pt-muted)!important;font-size:12px!important;font-weight:600!important;}
+.rail input,.rail select,.rail .wrap-inner{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;
+  color:var(--pt-text)!important;border-radius:10px!important;}
+.rail input:focus,.rail select:focus{border-color:var(--pt-accent)!important;box-shadow:0 0 0 3px rgba(79,140,255,.18)!important;}
+/* step buttons */
+.step-btn{border-radius:12px!important;font-weight:700!important;font-size:14px!important;padding:12px 16px!important;
+  border:1px solid var(--pt-border)!important;background:var(--pt-surface2)!important;color:var(--pt-text)!important;
+  transition:transform .12s ease,box-shadow .12s ease,border-color .12s ease!important;text-align:left!important;}
+.step-btn:hover{transform:translateY(-1px);border-color:var(--pt-accent)!important;box-shadow:0 6px 18px rgba(79,140,255,.25)!important;}
+.step-1{background:linear-gradient(120deg,var(--pt-accent),#3b6fe0)!important;border:none!important;color:#fff!important;
+  box-shadow:0 6px 20px rgba(79,140,255,.35)!important;}
+.step-2{border-color:rgba(34,211,238,.4)!important;color:var(--pt-cyan)!important;}
+.step-3{border-color:rgba(139,123,255,.4)!important;color:var(--pt-accent2)!important;}
+/* stage + panels */
+.stage-col{gap:14px!important;}
+.stage{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:16px!important;
+  padding:14px!important;box-shadow:0 8px 26px rgba(0,0,0,.3);}
+.stage iframe{border:1px solid var(--pt-border)!important;border-radius:12px!important;background:#0d1119!important;}
+.panel{background:var(--pt-surface)!important;border:1px solid var(--pt-border)!important;border-radius:14px!important;
+  padding:14px 18px!important;box-shadow:0 6px 20px rgba(0,0,0,.25);}
+.panel .prose h2{font-size:16px!important;color:#fff!important;border-bottom:1px solid var(--pt-border);padding-bottom:8px;}
+.panel .prose,.panel p,.panel li{color:var(--pt-text)!important;font-size:13.5px!important;}
+.panel code,.prose code{font-family:ui-monospace,'Cascadia Code',Consolas,monospace!important;background:var(--pt-surface2)!important;
+  color:var(--pt-cyan)!important;border:1px solid var(--pt-border);border-radius:6px;padding:1px 6px;font-size:12px!important;}
+.prose table{border-collapse:collapse!important;width:100%;}
+.prose th{background:var(--pt-surface2)!important;color:var(--pt-muted)!important;font:600 12px ui-monospace,'Cascadia Code',Consolas,monospace!important;
+  border:1px solid var(--pt-border)!important;padding:7px 10px!important;text-align:left;}
+.prose td{border:1px solid var(--pt-border)!important;padding:7px 10px!important;color:var(--pt-text)!important;font-size:12.5px!important;}
+.prose pre{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;border-radius:10px!important;}
+.prose pre code{color:var(--pt-text)!important;border:none;background:transparent!important;}
+/* tabs */
+.console-tabs .tab-nav{border-bottom:1px solid var(--pt-border)!important;gap:4px!important;margin-bottom:14px!important;}
+.console-tabs .tab-nav button{background:transparent!important;border:none!important;border-bottom:2px solid transparent!important;
+  color:var(--pt-muted)!important;font-weight:600!important;font-size:13.5px!important;padding:10px 16px!important;border-radius:0!important;}
+.console-tabs .tab-nav button.selected{color:var(--pt-cyan)!important;border-bottom-color:var(--pt-cyan)!important;
+  background:linear-gradient(180deg,transparent,rgba(34,211,238,.07))!important;}
+.tabitem{background:transparent!important;border:none!important;padding:0!important;}
+/* textareas / json */
+textarea,.code-json{background:var(--pt-surface2)!important;border:1px solid var(--pt-border)!important;color:var(--pt-text)!important;
+  border-radius:10px!important;font-family:ui-monospace,'Cascadia Code',Consolas,monospace!important;font-size:12.5px!important;}
+/* scrollbars */
+*::-webkit-scrollbar{width:10px;height:10px;}
+*::-webkit-scrollbar-track{background:var(--pt-bg);}
+*::-webkit-scrollbar-thumb{background:var(--pt-border);border-radius:8px;border:2px solid var(--pt-bg);}
+*::-webkit-scrollbar-thumb:hover{background:var(--pt-accent);}
+.evidence{margin-top:16px!important;}
+/* 窄屏封存证据宽表在 prose 容器内横滚（表格保持 table 布局），不撑破页面。 */
+.evidence .prose{overflow-x:auto;}
+/* 窄屏：约束容器/列的 min-content，宽内容内部横滚或纵排，页面不横向溢出。 */
+@media (max-width:640px){
+  .wrap,.contain,.column,.rail,.stage-col,.block,.form{min-width:0!important;}
+  /* 滚动容器切断 min-content 向上传播，外壳（fit-content）才肯缩到视口宽。 */
+  .prose{overflow-x:auto!important;}
+  /* 宽表改固定布局＋单元格换行，min-content 不再撑破窄屏。 */
+  .evidence table{table-layout:fixed!important;width:100%!important;}
+  .evidence td,.evidence th{word-break:break-all!important;white-space:normal!important;}
+  .console{flex-direction:column!important;}
+  .rail,.stage-col{width:100%!important;flex:0 0 auto!important;}
+  .pt-header{flex-wrap:wrap!important;gap:10px!important;}
+  .pt-badges{margin-left:0!important;flex-wrap:wrap!important;}
+  .pt-hero{flex-wrap:wrap!important;}
+  .pt-guide-steps{flex-direction:column!important;}
+  .pt-gstep{min-width:0!important;width:100%!important;}
+  .rail input,.rail select,.rail .wrap-inner{min-width:0!important;max-width:100%!important;}
+  .console-tabs .tab-nav{flex-wrap:wrap!important;}
+}
+.pt-footer{margin-top:22px;text-align:center;color:var(--pt-muted);font:500 12px ui-monospace,'Cascadia Code',Consolas,monospace;}
+/* 强制深色：Gradio 残留浅色的标签 pill / 文件组件 / 上传区 */
+.label,label>span,.block-label,.file-preview label,.upload-container .label{background:transparent!important;color:var(--pt-muted)!important;border:none!important;}
+[class*="label"]{background:transparent!important;background-color:transparent!important;background-image:none!important;color:var(--pt-muted)!important;border:none!important;box-shadow:none!important;}
+[class*="label"] *{color:var(--pt-muted)!important;background:transparent!important;}
+.block-label,.gradio-container label>span,span[data-testid="block-label"],.form .label{
+  background:transparent!important;background-color:transparent!important;background-image:none!important;
+  color:var(--pt-muted)!important;border:none!important;box-shadow:none!important;padding:0!important;}
+.file-preview,.file-preview table,.file-preview td,.file-preview tr,.file-preview tbody,.upload-container,.file-upload{background:var(--pt-surface2)!important;color:var(--pt-text)!important;border-color:var(--pt-border)!important;}
+.file-preview a,.file-name,.file-preview .file-name{color:var(--pt-cyan)!important;}
+.file-preview .file-size,.file-preview td{color:var(--pt-muted)!important;}
+.file-preview svg,.upload-container svg{fill:var(--pt-muted)!important;color:var(--pt-muted)!important;}
+.selected,.tab-nav button.selected{color:var(--pt-cyan)!important;}
+/* empty-state pipeline */
+.pt-empty{padding:26px 22px;display:flex;flex-direction:column;gap:18px;min-height:340px;justify-content:center;}
+.pt-empty-title{font-size:18px;font-weight:800;color:#fff;text-align:center;}
+.pt-steps{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;}
+.pt-step{min-width:0;background:var(--pt-surface2);border:1px solid var(--pt-border);border-radius:12px;
+  padding:12px 12px;display:flex;flex-direction:column;gap:5px;transition:border-color .15s,transform .15s;}
+.pt-step:hover{border-color:var(--pt-accent);transform:translateY(-2px);}
+.pt-step-n{font:700 11px ui-monospace,monospace;color:var(--pt-cyan);border:1px solid rgba(34,211,238,.35);
+  width:20px;height:20px;border-radius:6px;display:grid;place-items:center;}
+.pt-step-t{font-weight:700;color:var(--pt-text);font-size:14px;}
+.pt-step-d{color:var(--pt-muted);font-size:11.5px;}
+.pt-step-arrow{display:none;}
+@media (max-width:640px){.pt-steps{grid-template-columns:repeat(2,1fr);}}
+.pt-empty-hint{color:var(--pt-muted);font-size:13px;}
+.pt-empty-hint b{color:var(--pt-accent);}
+/* hero：利益先行的白话开场（借鉴研伴 Hero） */
+.pt-hero{display:flex;gap:20px;align-items:center;padding:22px 24px;margin-bottom:14px;
+  background:linear-gradient(120deg,rgba(79,140,255,.13),rgba(139,123,255,.09) 58%,rgba(34,211,238,.06));
+  border:1px solid var(--pt-border);border-radius:18px;box-shadow:0 8px 30px rgba(0,0,0,.3);}
+.pt-mascot{flex:0 0 auto;width:88px;height:88px;display:grid;place-items:center;
+  background:radial-gradient(circle at 50% 38%,rgba(79,140,255,.28),rgba(18,22,31,.55));
+  border:1px solid var(--pt-border);border-radius:22px;}
+.pt-hero-body{min-width:0;}
+.pt-hero-title{font-size:25px;font-weight:800;line-height:1.32;color:#fff;}
+.pt-hero-title em{font-style:normal;color:var(--pt-cyan);}
+.pt-hero-sub{margin-top:8px;font-size:14px;line-height:1.75;color:var(--pt-muted);max-width:820px;}
+.pt-hero-sub b{color:var(--pt-cyan);font-weight:700;}
+.pt-hero-chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:13px;}
+.pt-chip{font-size:12.5px;color:var(--pt-text);background:var(--pt-surface2);border:1px solid var(--pt-border);
+  padding:6px 12px;border-radius:999px;}
+/* 三步上手引导 */
+.pt-guide{margin-bottom:14px;padding:16px 20px;background:var(--pt-surface)!important;border:1px solid var(--pt-border);border-radius:16px;}
+.pt-guide-title{font:700 12px ui-monospace,'Cascadia Code',Consolas,monospace;letter-spacing:.16em;color:var(--pt-cyan);
+  text-transform:uppercase;margin-bottom:12px;}
+.pt-guide-steps{display:flex;gap:12px;flex-wrap:wrap;}
+.pt-gstep{flex:1;min-width:230px;display:flex;gap:12px;align-items:flex-start;background:var(--pt-surface2);
+  border:1px solid var(--pt-border);border-radius:12px;padding:12px 14px;transition:border-color .15s,transform .15s;}
+.pt-gstep:hover{border-color:var(--pt-accent);transform:translateY(-2px);}
+.pt-gn{flex:0 0 auto;width:26px;height:26px;border-radius:8px;display:grid;place-items:center;font-weight:800;font-size:13px;color:#fff;
+  background:linear-gradient(135deg,var(--pt-accent),var(--pt-accent2));}
+.pt-gstep b{display:block;color:var(--pt-text);font-size:13.5px;margin-bottom:3px;}
+.pt-gstep span{color:var(--pt-muted);font-size:12px;line-height:1.55;}
+/* 一键演示预设 */
+.preset-btn{border-radius:10px!important;font-size:12.5px!important;font-weight:600!important;text-align:left!important;
+  padding:9px 12px!important;border:1px dashed rgba(34,211,238,.4)!important;background:rgba(34,211,238,.06)!important;
+  color:var(--pt-text)!important;transition:border-color .12s,background .12s,transform .12s!important;}
+.preset-btn:hover{border-color:var(--pt-cyan)!important;background:rgba(34,211,238,.14)!important;transform:translateY(-1px);}
+.preset-hint,.preset-hint p{font-size:12px!important;color:var(--pt-muted)!important;line-height:1.6!important;}
+.preset-hint b{color:var(--pt-cyan)!important;}
+.rail .info{color:var(--pt-muted)!important;font-size:11px!important;line-height:1.5!important;opacity:.9;}
+/* 空态吉祥物 + 引导语 */
+.pt-empty-mascot{display:flex;justify-content:center;margin-bottom:2px;}
+.pt-empty-lead{color:var(--pt-text);font-size:14px;line-height:1.75;text-align:center;max-width:660px;margin:0 auto;}
+/* motion */
+@keyframes pt-rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
+@keyframes pt-drift{0%{transform:translate3d(0,0,0) scale(1)}50%{transform:translate3d(2%,1%,0) scale(1.05)}100%{transform:translate3d(0,0,0) scale(1)}}
+@keyframes pt-pulse{0%,100%{box-shadow:0 0 18px rgba(79,140,255,.40)}50%{box-shadow:0 0 30px rgba(34,211,238,.65)}}
+@keyframes pt-blink{0%,100%{opacity:1}50%{opacity:.35}}
+.gradio-container::before{animation:pt-drift 26s ease-in-out infinite;}
+.pt-header{animation:pt-rise .5s ease both;}
+.pt-hero{animation:pt-rise .5s .05s ease both;}
+.pt-guide{animation:pt-rise .5s .1s ease both;}
+.status-banner{animation:pt-rise .5s .08s ease both;}
+.rail{animation:pt-rise .55s .14s ease both;}
+.stage-col{animation:pt-rise .55s .2s ease both;}
+.console-tabs{animation:pt-rise .55s .26s ease both;}
+.evidence{animation:pt-rise .6s .32s ease both;}
+.pt-logo{animation:pt-pulse 3.2s ease-in-out infinite;}
+.pt-badge::before{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--pt-ok);
+  margin-right:6px;animation:pt-blink 2s ease-in-out infinite;}
+.step-btn:active{transform:translateY(0) scale(.985);}
+.panel{transition:border-color .15s ease,box-shadow .15s ease;}
+.panel:hover{border-color:#33405a!important;box-shadow:0 8px 26px rgba(0,0,0,.4)!important;}
+@media (prefers-reduced-motion: reduce){
+  .gradio-container::before,.pt-logo,.pt-badge::before{animation:none!important;}
+  .pt-header,.pt-hero,.pt-guide,.status-banner,.rail,.stage-col,.console-tabs,.evidence{animation:none!important;}
+}
+"""
+
+_MOBILE_HEAD = """<style>
+/* light-dom 外壳不受 Blocks(css=) 的 shadow 作用域管辖，窄屏宽度须在这里约束。 */
+@media (max-width:640px){
+  .gradio-container{width:100vw!important;max-width:100vw!important;min-width:0!important;}
+  .main.fillable{width:100%!important;max-width:100%!important;min-width:0!important;}
+}
+</style>"""
+
+_HEADER = """
+<div class="pt-header">
+  <div class="pt-logo"><svg width="26" height="26" viewBox="0 0 24 24" fill="none">
+    <path d="M6 4l12 8-12 8V4z" fill="#fff" opacity=".95"/>
+    <circle cx="18.5" cy="5.5" r="2.4" fill="#22d3ee"/></svg></div>
+  <div class="pt-brand"><div class="pt-name">Play<em>Test</em></div>
+    <div class="pt-tag">AI 试玩员 · 自动玩游戏 · 找 bug · 可复现 · 给补丁</div></div>
+  <div class="pt-badges"><span class="pt-badge">GSPP v0.1</span><span class="pt-badge v">可复现验证</span><span class="pt-badge">MIT</span></div>
+</div>
+"""
+
+
+def _mascot(size: int) -> str:
+    """友好的试玩员机器人（借鉴研伴 Owl 吉祥物：让冷工具有一张脸）。"""
+    return (
+        f'<svg width="{size}" height="{size}" viewBox="0 0 64 64" fill="none" aria-hidden="true">'
+        '<line x1="32" y1="20" x2="32" y2="12" stroke="#8b7bff" stroke-width="2.5"/>'
+        '<circle cx="32" cy="10" r="3" fill="#8b7bff"/>'
+        '<rect x="9" y="30" width="5" height="12" rx="2.5" fill="#4f8cff"/>'
+        '<rect x="50" y="30" width="5" height="12" rx="2.5" fill="#4f8cff"/>'
+        '<rect x="14" y="20" width="36" height="30" rx="9" fill="#1b2333" stroke="#4f8cff" stroke-width="2"/>'
+        '<circle cx="25" cy="33" r="4.5" fill="#22d3ee"/><circle cx="39" cy="33" r="4.5" fill="#22d3ee"/>'
+        '<circle cx="26.5" cy="31.5" r="1.5" fill="#fff"/><circle cx="40.5" cy="31.5" r="1.5" fill="#fff"/>'
+        '<path d="M25 42 q7 5 14 0" stroke="#34d399" stroke-width="2.5" fill="none" stroke-linecap="round"/></svg>'
+    )
+
+
+_CREATOR_HERO = """
+<div class="pt-hero">
+  <div class="pt-mascot">""" + _mascot(64) + """</div>
+  <div class="pt-hero-body">
+    <div class="pt-hero-title">上传你的游戏，<em>AI 帮你体检＋出优化方案</em></div>
+    <div class="pt-hero-sub">AI 会自己玩一遍你的游戏、读懂它的代码，给一份<b>人话体检报告</b>：
+      哪里有报错崩溃（可复现修复）、哪里能改进（玩法/平衡/UX/代码）。先拿下面的精品演示试试。</div>
+    <div class="pt-hero-chips">
+      <span class="pt-chip">🎮 真实精品演示 · 2048</span>
+      <span class="pt-chip">📋 人话体检报告</span>
+      <span class="pt-chip">💡 优化建议 · 引用代码</span>
+      <span class="pt-chip">🔧 报错可复现修复</span>
+    </div>
+  </div>
+</div>
+"""
+
+_GUIDE = """
+<div class="pt-guide">
+  <div class="pt-guide-title">三步上手 · 跟着点就行</div>
+  <div class="pt-guide-steps">
+    <div class="pt-gstep"><span class="pt-gn">1</span><div><b>点「① 开始试玩」</b><span>AI 自动玩游戏、找出藏着的 bug，画面和「人话版」结论实时出现在右边。</span></div></div>
+    <div class="pt-gstep"><span class="pt-gn">2</span><div><b>点「② 一键复现」</b><span>证明这个 bug 不是偶然：新开一个浏览器重跑，逐帧一模一样。</span></div></div>
+    <div class="pt-gstep"><span class="pt-gn">3</span><div><b>点「③ 自动修复」</b><span>给出修复补丁并验证「红转绿」，还会检查别处没被改坏。</span></div></div>
+  </div>
+</div>
+"""
+
+_EMPTY_STATE = """
+<div class="pt-empty">
+  <div class="pt-empty-mascot">""" + _mascot(56) + """</div>
+  <div class="pt-empty-title">准备好了吗？点左边的 ① 开始试玩</div>
+  <div class="pt-empty-lead">AI 会自己打开游戏、自己玩、自己找 bug。游戏画面和「人话版」结论会出现在这里。<br>
+    不知道选什么？点左侧任一「一键演示」，再点 <b>① 开始试玩</b> 就能看效果。</div>
+  <div class="pt-steps">
+    <div class="pt-step"><span class="pt-step-n">1</span><span class="pt-step-t">读状态</span><span class="pt-step-d">看懂游戏现在的样子</span></div>
+    <div class="pt-step-arrow">→</div>
+    <div class="pt-step"><span class="pt-step-n">2</span><span class="pt-step-t">定动作</span><span class="pt-step-d">决定下一步按什么</span></div>
+    <div class="pt-step-arrow">→</div>
+    <div class="pt-step"><span class="pt-step-n">3</span><span class="pt-step-t">判缺陷</span><span class="pt-step-d">判断有没有 bug</span></div>
+    <div class="pt-step-arrow">→</div>
+    <div class="pt-step"><span class="pt-step-n">4</span><span class="pt-step-t">复现</span><span class="pt-step-d">证明谁都能重现</span></div>
+    <div class="pt-step-arrow">→</div>
+    <div class="pt-step"><span class="pt-step-n">5</span><span class="pt-step-t">修复</span><span class="pt-step-d">给出修复补丁</span></div>
+    <div class="pt-step-arrow">→</div>
+    <div class="pt-step"><span class="pt-step-n">6</span><span class="pt-step-t">回归</span><span class="pt-step-d">确认别处没改坏</span></div>
+  </div>
+  <div class="pt-empty-hint">这是 AI 试玩员的完整流水线：从「看懂游戏」到「修好并回归」，全程自动、全程可解释。</div>
+</div>
+"""
+
+
+def _theme() -> gr.themes.Base:
+    # 用内置 Soft() 作基底（其字体为安全的内置 Font 对象，避免自定义字符串 font
+    # 触发 Gradio6 launch() is_custom_theme 比较崩溃，也不引外部 Google Fonts）。
+    return gr.themes.Soft().set(
+        body_background_fill="#0b0e14", body_text_color="#e7eaf2",
+        block_background_fill="#12161f", block_border_color="#242c3d", block_label_text_color="#8f97ab",
+        block_label_background_fill="transparent", block_label_border_color="transparent",
+        block_label_shadow="none", block_title_text_color="#e7eaf2", border_color_primary="#242c3d", border_color_accent="#4f8cff",
+        button_primary_background_fill="#4f8cff", button_primary_text_color="#ffffff",
+        button_secondary_background_fill="#171c28", button_secondary_text_color="#e7eaf2",
+        input_background_fill="#171c28", input_border_color="#242c3d", input_placeholder_color="#8f97ab",
+        background_fill_primary="#0b0e14", background_fill_secondary="#12161f",
+        color_accent_soft="#171c28", shadow_spread="0px",
+    )
+
+
+def _analyze_dir(gdir: pathlib.Path, *, uploaded_entry: pathlib.Path | None = None) -> str:
+    from .analyze import analyze_game, render_report_md
+
+    src = gdir
+    if uploaded_entry is None and (gdir / "original").is_dir():
+        src = gdir / "original"
+    index = uploaded_entry or gdir / "index.html"
+    if not index.is_file():
+        return "❌ 找不到 index.html，请确认上传的是网页游戏（含 index.html）。"
+    if not _BROWSER_SLOT.acquire(timeout=90):
+        return "⏳ 前面还有任务在跑，请稍后重试。"
+    try:
+        if uploaded_entry is not None:
+            ep = run_upload_trial(gdir, index)
+        else:
+            ep = _pw(run_episode, index.resolve().as_uri(), 20261105,
+                     POLICIES["curiosity"](seed=20261105), max_steps=20)
+    finally:
+        _BROWSER_SLOT.release()
+    if ep.error:
+        detail = "未能在隔离环境完成试玩，请检查输入和所需素材" if uploaded_entry is not None else f"`{ep.error}`"
+        report = analyze_game(src, None, _client)
+        return f"{render_report_md(report, trial_completed=False)}\n\n> ⚠️ 试玩中断（{detail}），以上建议基于代码阅读。"
+    incomplete = uploaded_entry is not None and ep.resources_blocked
+    report = render_report_md(analyze_game(src, ep, _client), trial_completed=not incomplete)
+    if incomplete:
+        report += "\n\n> 部分资源未加载。请在 ZIP 中包含游戏所需的本地文件后重试。"
+    return report
+
+
+def do_analyze(game: str) -> str:
+    return _analyze_dir(GAMES_DIR / game)
+
+
+def do_analyze_upload(file: str | None, url: str | None) -> str:
+    import tempfile
+
+    url = (url or "").strip()
+    if file is None and not url:
+        return "请上传游戏 HTML/zip，或填写游戏 URL。"
+    staging = WORK / "uploads"
+    staging.mkdir(mode=0o700, parents=True, exist_ok=True)
+    with tempfile.TemporaryDirectory(dir=staging) as directory:
+        up = pathlib.Path(directory)
+        try:
+            if file is not None:
+                stage_upload(pathlib.Path(file), up)
+            else:
+                (up / "index.html").write_bytes(fetch_public_html(url))
+            index = entry_point(up)
+        except UploadError as exc:
+            return f"❌ {exc}"
+        except OSError:
+            return "❌ 游戏文件无法读取，请重新上传。"
+        return _analyze_dir(up, uploaded_entry=index)
+
+
+def build() -> gr.Blocks:
+    names = game_names()
+    arms = [(lbl, val) for lst in ARMS.values() for (lbl, val) in lst]
+
+    with gr.Blocks(title="PlayTest · AI 试玩员", head=_MOBILE_HEAD, delete_cache=(300, 1800)) as demo:
+        gr.HTML(_HEADER)
+        gr.HTML(_CREATOR_HERO)
+        llm_banner = gr.Markdown(_llm_banner(), elem_classes=["status-banner"])
+        with gr.Row(elem_classes=["console"]):
+            with gr.Column(scale=1, elem_classes=["rail"]):
+                gr.HTML("<div class='rail-title'>AI 体检 · 选个游戏</div>")
+                analysis_game = gr.Dropdown(["2048"] + [g for g in names if g != "2048"],
+                                            value="2048", label="分析的游戏",
+                                            info="选一个游戏让 AI 试玩＋读码分析。2048 是 MIT 精品演示，零接入即可分析。")
+                analyze_btn = gr.Button("🔍 AI 试玩分析", variant="primary", elem_classes=["step-btn", "step-1"])
+                gr.HTML("<div class='rail-title'>上传你的游戏 · 开发中也可以</div>")
+                upload_file = gr.File(label="游戏 HTML 或 zip", file_types=[".html", ".zip"],
+                                      file_count="single")
+                upload_url = gr.Textbox(label="或游戏 URL", placeholder="https://你的游戏地址")
+                upload_btn = gr.Button("📤 上传并分析", elem_classes=["step-btn", "step-2"])
+            with gr.Column(scale=3, elem_classes=["stage-col"]):
+                analysis_report = gr.Markdown(
+                    "点左边 **🔍 AI 试玩分析**，AI 会玩一遍＋读码，给出人话体检报告（优化建议＋报错修复）。",
+                    elem_classes=["panel"])
+        gr.HTML("<div class='rail-title' style='margin:20px 0 10px'>开发者模式 · 完整复现闭环</div>")
+        gr.HTML(_GUIDE)
+        with gr.Row(elem_classes=["console"]):
+            with gr.Column(scale=1, elem_classes=["rail"]):
+                gr.HTML("<div class='rail-title'>一键演示 · 点一下选好场景</div>")
+                preset_hint = gr.Markdown("不知道选什么？点下面任一演示，再点 **① 开始试玩**。",
+                                          elem_classes=["preset-hint"])
+                preset_btns = []
+                for label, g, a, p, s, hint in _PRESETS:
+                    preset_btns.append((gr.Button(label, elem_classes=["preset-btn"]), (g, a, p, s, hint)))
+                gr.HTML("<div class='rail-title'>自定义 · 控制台</div>")
+                game = gr.Dropdown(names, value=names[0] if names else None, label="夹具游戏",
+                                   info="选一个要体检的小游戏（内置演示游戏，都是真实可玩的网页游戏）。")
+                arm = gr.Dropdown(arms, value="?maxgap=6", label="缺陷臂",
+                                  info="要不要故意埋个 bug 来演示？「有缺陷臂」=已埋 bug，看 AI 能否找出；「干净臂」=正常游戏，AI 应报告没问题。")
+                policy = gr.Dropdown(sorted(POLICIES), value="curiosity", label="策略",
+                                     info="AI 用什么思路玩：curiosity 好奇探索（推荐）· clue 按线索 · random 随机 · llm 靠大模型（需配置端点）。")
+                seed = gr.Number(value=20261105, precision=0, label="随机种子",
+                                 info="重玩编号：同一数字=同一种玩法可精确重放；换个数字=换种玩法再找。")
+                gr.HTML("<div class='rail-title'>三步闭环 · 跟着点</div>")
+                scan_btn = gr.Button("① 开始试玩", variant="primary", elem_classes=["step-btn", "step-1"])
+                replay_btn = gr.Button("② 一键复现", elem_classes=["step-btn", "step-2"])
+                fix_btn = gr.Button("③ 自动修复", elem_classes=["step-btn", "step-3"])
+            with gr.Column(scale=3, elem_classes=["stage-col"]):
+                embed = gr.HTML(_EMPTY_STATE, label="游戏画面", elem_classes=["stage"])
+                verdict = gr.Markdown("", elem_classes=["panel"])
+                with gr.Accordion("开发者细节（原始状态 / 决策流 / 技术披露）", open=False):
+                    state_tbl = gr.Markdown("", elem_classes=["panel"])
+                    stream = gr.Markdown("", elem_classes=["panel"])
+
+        with gr.Tabs(elem_classes=["console-tabs"]):
+            with gr.Tab("复现包"):
+                pack_state = gr.State(None)
+                pack_out = gr.File(label="下载的复现包", interactive=False)
+                pack_out.GRADIO_CACHE = str(WORK / "packs")
+                paste = gr.Textbox(label="或粘贴一份复现包 JSON", lines=6, placeholder='{ "schema": "gspp/repro/1", ... }')
+                replay_md = gr.Markdown("", elem_classes=["panel"])
+                replay_json = gr.JSON(label="verification")
+            with gr.Tab("修复补丁"):
+                gr.Markdown(
+                    "配了推理端点时补丁由模型生成；**没配时由这里人工提供**，"
+                    "此时界面会明确标注『补丁来自人工』，不会把人的成绩记到模型头上。",
+                    elem_classes=["panel"])
+                old = gr.Textbox(label="old（必须逐字来自源码且全文只出现一次）", lines=3,
+                                 value="var gap = i === 0 ? 0 : 1 + Math.floor(Math.random() * G.maxGap);")
+                new = gr.Textbox(label="new", lines=3,
+                                 value="var gap = i === 0 ? 0 : 1 + Math.floor(Math.random() * Math.min(G.maxGap, G.reach));")
+                fix_md = gr.Markdown("", elem_classes=["panel"])
+                fix_json = gr.JSON(label="fix result")
+            with gr.Tab("基准与判据"):
+                gr.Markdown(
+                    "## 用大白话讲，AI 能找出这 5 类问题\n\n"
+                    "| 问题 | 通俗解释 | 专业代号 |\n|---|---|---|\n"
+                    "| 崩溃 | 游戏直接报错 / 闪退 | `crash` |\n"
+                    "| 违反规则 | 违反了游戏自己声明的规则（如血量变负） | `invariant_violation` |\n"
+                    "| 卡死 | 赢不了也死不掉，像走进死胡同 | `softlock` |\n"
+                    "| 赢不了 | 能到的结局全是失败，努力也没用 | `unwinnable` |\n"
+                    "| 按钮没反应 | 看着能点、点了没反应，功能没接上 | `ui_dead_end` |\n\n"
+                    "下面是给开发者看的精确判据（普通用户可跳过）。\n\n"
+                    "## 缺陷分类\n\n"
+                    "| kind | 判据 | 需要声明 |\n|---|---|---|\n"
+                    "| `crash` | 未捕获异常 / 页面错误上升 | — |\n"
+                    "| `invariant_violation` | 作者声明的不变量被违反 | `invariants()` |\n"
+                    "| `softlock` | horizon 内到不了任何终局：赢不了也死不掉 | `snapshot/restore` + `key` |\n"
+                    "| `unwinnable` | 可达终局全为失败 | 同上 |\n"
+                    "| `ui_dead_end` | 控件可见可点，派发后指纹不变（含 40 帧二次确认），且整条 click 链上量不到监听器 | 兜底模式 |\n\n"
+                    "🔴 探测被 horizon 或预算截断时**只报『该深度内未找到』，不断言『不存在赢的路径』**。\n\n"
+                    "## 完整跑法\n"
+                    "```bash\npython -m playtest.cli scan games/maze-exit --seeds 20261105\n"
+                    "python -m playtest.cli replay out/scan/<pack>.json   # 不可复现则退出码 1，可进 CI\n"
+                    "python -m benchmark.run                              # 两臂对照的基准表\n```",
+                    elem_classes=["panel"])
+                gr.Markdown(_llm_banner(), elem_classes=["status-banner"])
+            with gr.Tab("接入与限制"):
+                gr.Markdown(
+                    "## 接入：两种模式\n\n"
+                    "**注册模式（实测中位数 29 行）** —— 高保真：\n"
+                    "```js\nwindow.__GSPP__.register({\n"
+                    "  meta: { id: 'my-game', ticksPerAction: 6 },\n"
+                    "  reset: () => newGame(),\n"
+                    "  read:  () => ({ level: G.level, score: G.score, hp: G.hp }),\n"
+                    "  actions: () => [{ name: 'jump' }, { name: 'wait' }],\n"
+                    "  apply: (a) => a.name === 'jump' && tryJump(),\n"
+                    "  isOver: (s) => s.hp <= 0 || s.won, isWin: (s) => !!s.won,\n"
+                    "  key: (s) => ({ level: s.level, hp: s.hp }),   // 状态等价投影\n"
+                    "  snapshot: () => G.serialize(), restore: (st) => G.loadFrom(st)\n});\n```\n\n"
+                    "注册块行数**已实测**：11–48 行（中位数 29），非空非注释 11–44 行；"
+                    "现读 `python tools/adapter_linecount.py`（限定词不算测量，旧稿那句「约 20」已撤）。\n\n"
+                    "**兜底模式（0 行）** —— 什么都没写的游戏自动降级："
+                    "从可见文本、按钮 disabled 集合、输入框值、canvas 降采样像素指纹推断状态；"
+                    "从可交互元素 + 常用键集推断动作。本仓库 `games/clicker-quest/` 一行协议都没接，"
+                    "工具照样能发现那个没有 handler 的按钮并产出可回放复现包。\n\n"
+                    "## 已知限制（诚实清单）\n"
+                    "1. 虚拟时钟把时间量化到帧栅格 ⇒ 依赖真实墙钟做手感的（节拍、连招窗口）保真度下降。\n"
+                    "2. `crypto.getRandomValues` 不受种子控制 ⇒ 用它随机的游戏**不可复现**，工具会明说。\n"
+                    "3. WebGL canvas 像素指纹跨 GPU 未必逐位一致 ⇒ 兜底模式跨机复现强度弱于注册模式。\n"
+                    "4. 可达性探测受 horizon/预算限制；截断时不下强结论。\n"
+                    "5. 状态里带单调计数器又没声明 `key` 的游戏，探测会截断而非误判 —— 宁可不报也不乱报。\n"
+                    "6. iframe 内游戏需把 URL 指向内层 frame；跨域 iframe 不支持。",
+                    elem_classes=["panel"])
+        gr.Markdown(_static_evidence(), elem_classes=["panel", "evidence"])
+        gr.HTML("<div class='pt-footer'>PlayTest · 录屏不是证据，可复现才是 · MIT · evidence/corpus.json 现读</div>")
+
+        def checked_upload_path(value: str | pathlib.Path) -> str:
+            root = pathlib.Path(upload_file.GRADIO_CACHE).resolve()
+            path = pathlib.Path(value)
+            if path.is_absolute() and path.is_relative_to(root) and ".." not in path.parts:
+                if str(path) in demo.upload_file_set or path in demo.upload_file_set:
+                    resolved = path.resolve()
+                    if resolved.is_relative_to(root) and resolved.is_file():
+                        return str(resolved)
+            raise gr.Error("文件不在本次应用的上传缓存中，请重新上传。")
+
+        # Gradio moves FileData into its cache before it invokes the event function.
+        async def intake(value: str | pathlib.Path | None) -> str | None:
+            return None if value is None else checked_upload_path(value)
+
+        upload_file.async_move_resource_to_block_cache = intake
+
+        def analyze_uploaded_file(file: dict | None, url: str | None) -> str:
+            return do_analyze_upload(checked_upload_path(file["path"]) if file is not None else None, url)
+
+        analyze_btn.click(do_analyze, [analysis_game], [analysis_report])
+        upload_btn.click(analyze_uploaded_file, [upload_file, upload_url], [analysis_report], preprocess=False)
+        scan_btn.click(do_scan, [game, arm, policy, seed], [embed, verdict, state_tbl, stream, pack_state]) \
+            .then(lambda p: p if p else gr.skip(), pack_state, pack_out)
+        replay_btn.click(do_replay, [pack_state, paste], [replay_md, replay_json])
+        fix_btn.click(do_fix, [game, pack_state, old, new], [fix_md, fix_json])
+        for btn, (g, a, p, s, hint) in preset_btns:
+            btn.click(lambda g=g, a=a, p=p, s=s, hint=hint: _apply_preset(g, a, p, s, hint),
+                      None, [game, arm, policy, seed, preset_hint])
+    return demo
+
+
+class _DownloadGuard:
+    def __init__(self, app, roots):
+        self.app = app
+        self.roots = tuple(p.resolve() for p in roots)
+
+    async def __call__(self, scope, receive, send):
+        from starlette._utils import get_route_path
+        from starlette.responses import PlainTextResponse
+
+        if scope["type"] == "http":
+            path = get_route_path(scope)
+            prefix = next((p for p in ("/gradio_api/file=", "/gradio_api/file/", "/file=", "/file/")
+                           if path.startswith(p)), None)
+            if prefix:
+                candidate = pathlib.Path(path[len(prefix):])
+                try:
+                    allowed = (candidate.is_absolute() and ".." not in candidate.parts
+                               and any(candidate.is_relative_to(root) and candidate.resolve().is_relative_to(root)
+                                       for root in self.roots))
+                except (OSError, RuntimeError, ValueError):
+                    allowed = False
+                if not allowed:
+                    await PlainTextResponse("File not available", status_code=403)(scope, receive, send)
+                    return
+        await self.app(scope, receive, send)
+
+
+def launch(server_name: str | None = None, server_port: int = 7860) -> None:
+    from starlette.middleware import Middleware
+
+    if sys.platform != "linux":
+        server_name = server_name or "127.0.0.1"
+        if server_name not in {"127.0.0.1", "localhost", "::1"}:
+            raise ValueError("公开上传试玩需要 Linux 网络隔离；当前系统只能绑定回环地址。")
+    else:
+        server_name = server_name or "0.0.0.0"
+    os.environ.setdefault("GRADIO_TEMP_DIR", str(WORK / "incoming"))
+    roots = (GAMES_DIR, WORK / "packs")
+    build().launch(server_name=server_name, server_port=server_port, max_file_size=ZIP_LIMIT,
+                   theme=_theme(), css=_CSS, allowed_paths=[str(p) for p in roots],
+                   app_kwargs={"middleware": [Middleware(_DownloadGuard, roots=roots)]})
diff --git a/tests/m10_analyze.py b/tests/m10_analyze.py
index 3ef23fc..7ea7449 100644
--- a/tests/m10_analyze.py
+++ b/tests/m10_analyze.py
@@ -1,77 +1,263 @@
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
         })()
 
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
+def test_upload_worker_json_roundtrip_preserves_behavior_evidence():
+    import tempfile
+    from unittest.mock import patch
+    from playtest import agent, env, upload
+
+    trace = [{"i": 0, "action": "ArrowRight", "frame": 1, "hash_before": "sha256:a",
+              "hash_after": "sha256:b", "over": False, "win": False,
+              "errors": 0, "violations": []}]
+    episode = agent.EpisodeResult(
+        seed=20261105, policy="curiosity", steps=1, frames=1, distinct_states=2,
+        reached_over=False, reached_win=False, action_trace=trace,
+    )
+    with tempfile.TemporaryDirectory() as td:
+        root = pathlib.Path(td)
+        (root / "index.html").write_text("<button>Mine</button>", encoding="utf-8")
+        with patch.object(agent, "run_episode", return_value=episode), \
+                patch.object(env, "shutdown_browser"), patch.object(upload, "_reap_children"):
+            worker_payload = upload._isolated_trial(root, root / "index.html")
+        restored = SimpleNamespace(**json.loads(json.dumps(worker_payload)))
+        assert restored.action_trace == trace
+        evidence = {"type": "behavior", "start_step": 1, "end_step": 1, "relation": "changed"}
+        client = FakeClient(payload(source_item(evidence, problem="右移后状态改变",
+                                                suggestion="保持右移反馈")))
+        report = analyze_game(root, restored, client)
+        assert report.evidence_counts == {"submitted": 1, "accepted": 1, "rejected": 0}
+        assert '"action": "ArrowRight"' in client.last_messages[1]["content"]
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
     r = analyze_game(GAMES, None, FakeClient(None, available=False))
     assert r.degraded and r.suggestions == []
 
 
 def test_degraded_on_complete_none():
     # 端点可用但调用失败（超时/HTTPError/解析失败 → complete 返回 None）：
     # 必须降级标注，不能静默空报告伪装实跑。
     c = FakeClient(None, available=True)
     c.cfg = type("C", (), {"available": lambda self: True,
                            "reason_unavailable": lambda self: ""})()
     r = analyze_game(GAMES, None, c)
     assert r.degraded, "complete→None 必须 degraded=True"
     assert r.suggestions == []
+    assert r.degrade_reason == "模型返回无法解析"
     md = render_report_md(r)
     assert "暂不可用" in md or "失败" in md
 
 
+def test_degraded_http_error_redacts_raw_body():
+    marker = "SYNTHETIC_HTTP_BODY_MARKER"
+    client = FakeClient(None)
+    client.stat = SimpleNamespace(last_error=f"HTTPError 401: {marker}")
+    report = analyze_game(GAMES, None, client)
+    assert report.degrade_reason == "HTTP 401"
+    assert marker not in report.degrade_reason
+    assert marker not in render_report_md(report)
+
+
+def test_degraded_non_http_error_redacts_exception_message():
+    marker = "SYNTHETIC_EXCEPTION_MARKER"
+    client = FakeClient(None)
+    client.stat = SimpleNamespace(last_error=f"ConnectionError: {marker}")
+    report = analyze_game(GAMES, None, client)
+    assert report.degrade_reason == "LLMClient"
+    assert marker not in report.degrade_reason
+    assert marker not in render_report_md(report)
+
+
 def test_report_md_labels_advice():
     r = analyze_game(GAMES, None, FakeClient(GOOD))
     md = render_report_md(r)
-    assert "供参考" in md and "撤销" in md
+    assert "供参考" in md and "重开" in md
 
 
 def test_report_md_honest_negative():
     r = analyze_game(GAMES, None, FakeClient(GOOD))
     md = render_report_md(r)
     assert "未发现崩溃/报错" in md
 
 
@@ -166,14 +352,757 @@ def test_upload_zip_bomb_rejected():
     with tempfile.TemporaryDirectory() as td:
         zp = pathlib.Path(td) / "bomb.zip"
         with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
             z.writestr("big.html", b"\0" * 21_000_000)  # 解压 21MB > 20MB 限
         msg = do_analyze_upload(str(zp), "")
         assert "20MB" in msg or "❌" in msg
 
 
+def test_upload_staging_removed_after_report():
+    import tempfile
+    from unittest.mock import patch
+    from playtest import ui
+
+    with tempfile.TemporaryDirectory() as tmp:
+        base = pathlib.Path(tmp)
+        sample = base / "mine.html"
+        sample.write_text("<button>Mine</button>", encoding="utf-8")
+        staging = []
+
+        def analyze(game_dir, **kwargs):
+            staging.append(game_dir)
+            assert (game_dir / "index.html").read_bytes() == sample.read_bytes()
+            return "size-bounded report"
+
+        with patch.object(ui, "WORK", base / "work"), patch.object(ui, "_analyze_dir", analyze):
+            assert ui.do_analyze_upload(str(sample), "") == "size-bounded report"
+        assert len(staging) == 1 and not staging[0].exists(), "上传副本在分析返回后仍留在磁盘"
+        assert sample.exists(), "组件原始文件由 Gradio 管理，不能删掉正被界面使用的文件"
+
+
+def test_upload_rejects_invalid_zip_with_clear_message():
+    import tempfile
+    from playtest.ui import do_analyze_upload
+
+    with tempfile.TemporaryDirectory() as tmp:
+        sample = pathlib.Path(tmp) / "handmade.zip"
+        sample.write_bytes(b"This file is not a ZIP archive.")
+        msg = do_analyze_upload(str(sample), "")
+        assert "ZIP" in msg and "重新" in msg
+
+
+def test_upload_uses_isolated_runner_for_file_analysis():
+    import tempfile
+    from unittest.mock import patch
+    from playtest import ui
+
+    with tempfile.TemporaryDirectory() as tmp:
+        sample = pathlib.Path(tmp) / "mine.html"
+        sample.write_text("<button>Mine</button>", encoding="utf-8")
+        with patch.object(ui, "_client", FakeClient(None, available=False)), \
+                patch.object(ui, "run_episode", side_effect=AssertionError("普通试玩器不应接收上传文件")):
+            msg = ui.do_analyze_upload(str(sample), "")
+        assert "AI 体检报告" in msg and "AI 试玩了" in msg
+
+
+def test_upload_rejects_credentials_without_a_request():
+    from playtest.ui import do_analyze_upload
+
+    msg = do_analyze_upload(None, "https://demo-user@games.example.invalid/game.html")
+    assert "凭据" in msg and "抓取 URL 失败" not in msg
+
+
+def test_upload_url_direct_response_preserves_game_bytes():
+    import io
+    import socket
+    from unittest.mock import Mock, patch
+    from playtest import upload
+
+    body = b"<!doctype html><button>Mine</button>"
+    address = ("93.184.216.34", 443)
+    remote = Mock()
+    remote.makefile.return_value = io.BytesIO(
+        b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
+    )
+    tls = Mock()
+    tls.wrap_socket.return_value = remote
+    with patch.object(upload.socket, "getaddrinfo", return_value=[
+        (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", address),
+    ]), patch.object(upload.socket, "socket", return_value=remote), \
+            patch.object(upload.ssl, "create_default_context", return_value=tls):
+        result = upload._direct_response("https://game.example.invalid/level.html")
+    assert result == body
+    remote.connect.assert_called_once_with(address)
+    tls.wrap_socket.assert_called_once_with(remote, server_hostname="game.example.invalid")
+
+
+def test_upload_zip_preserves_relative_assets():
+    import tempfile
+    import zipfile
+    from unittest.mock import patch
+    from playtest import ui
+
+    with tempfile.TemporaryDirectory() as tmp:
+        sample = pathlib.Path(tmp) / "mine.zip"
+        with zipfile.ZipFile(sample, "w") as archive:
+            archive.writestr("game/index.html", '<main></main><script src="../assets/game.js"></script>')
+            archive.writestr("assets/game.js", 'document.querySelector("main").innerHTML = "<button>Mine</button>";')
+        with patch.object(ui, "_client", FakeClient(None, available=False)):
+            msg = ui.do_analyze_upload(str(sample), "")
+        assert "AI 试玩了" in msg and "试玩中断" not in msg, msg
+
+
+def test_upload_post_mortem_keeps_sandbox():
+    from unittest.mock import patch
+    from playtest import agent, env
+    from playtest.upload import ORIGIN, UploadSite
+
+    games = GAMES.parent.parent
+    site = UploadSite(games / "blocky-jump")
+    calls = []
+
+    def check_boundary(*args, **kwargs):
+        calls.append(kwargs.get("sandboxed"))
+        assert kwargs.get("sandboxed") is True, "终局诊断必须保持上传沙箱"
+        return None
+
+    try:
+        with patch.object(agent, "diagnose", check_boundary):
+            episode = agent.run_episode(
+                ORIGIN + "/index.html?maxgap=6", 20261105, agent.POLICIES["curiosity"](seed=20261105),
+                max_steps=40, probe_every=100, stagnation_trigger=100, offline=site, sandboxed=True,
+            )
+        assert calls == [True] and not episode.error, (calls, episode.error, episode.steps)
+    finally:
+        env.shutdown_browser()
+
+
+def test_upload_rejects_uncommon_zip_compression():
+    import tempfile
+    import zipfile
+    from playtest.ui import do_analyze_upload
+
+    with tempfile.TemporaryDirectory() as tmp:
+        sample = pathlib.Path(tmp) / "mine.zip"
+        with zipfile.ZipFile(sample, "w", compression=zipfile.ZIP_BZIP2) as archive:
+            archive.writestr("index.html", "<button>Mine</button>")
+        msg = do_analyze_upload(str(sample), "")
+        assert "ZIP" in msg and "Deflate" in msg, msg
+
+
+def test_zip_unpack_timeout_cleans_staging():
+    import subprocess
+    import tempfile
+    import zipfile
+    from unittest.mock import patch
+    from playtest import ui, upload
+
+    with tempfile.TemporaryDirectory() as tmp:
+        base = pathlib.Path(tmp)
+        source = base / "mine.zip"
+        with zipfile.ZipFile(source, "w") as archive:
+            archive.writestr("index.html", "<button>Mine</button>")
+        work = base / "work"
+        with patch.object(ui, "WORK", work), patch.object(ui, "_client", FakeClient(None, available=False)), \
+                patch.object(upload, "_run_worker", side_effect=subprocess.TimeoutExpired("upload worker", 10)):
+            msg = ui.do_analyze_upload(str(source), "")
+        assert "ZIP" in msg and "超时" in msg, msg
+        assert not list((work / "uploads").iterdir())
+
+
+def test_incomplete_trial_does_not_claim_no_crash():
+    report = analyze_game(GAMES, None, FakeClient(GOOD))
+    text = render_report_md(report, trial_completed=False)
+    assert "无法判断是否有崩溃或报错" in text and "未发现崩溃/报错" not in text
+
+
+def test_upload_reports_missing_local_asset():
+    import tempfile
+    from unittest.mock import patch
+    from playtest import ui
+
+    with tempfile.TemporaryDirectory() as tmp:
+        sample = pathlib.Path(tmp) / "mine.html"
+        sample.write_text('<button>Mine</button><script src="missing-game-script.js"></script>', encoding="utf-8")
+        with patch.object(ui, "_client", FakeClient(None, available=False)):
+            msg = ui.do_analyze_upload(str(sample), "")
+        assert "AI 试玩了" in msg and "部分资源未加载" in msg, msg
+        assert "无法判断是否有崩溃或报错" in msg and "未发现崩溃/报错" not in msg, msg
+
+
+def test_gradio_creator_file_accepts_only_registered_uploads():
+    import asyncio
+    import tempfile
+    from unittest.mock import patch
+    from playtest import ui
+
+    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GRADIO_TEMP_DIR": tmp}):
+        demo = ui.build()
+        component = next(block for block in demo.blocks.values()
+                         if getattr(block, "label", None) == "游戏 HTML 或 zip")
+        uploaded = pathlib.Path(tmp) / "uploaded.html"
+        unregistered = pathlib.Path(tmp) / "unregistered.html"
+        for sample in (uploaded, unregistered):
+            sample.write_text("<button>Mine</button>", encoding="utf-8")
+        demo.upload_file_set.add(uploaded)
+        assert asyncio.run(component.async_move_resource_to_block_cache(str(uploaded))) == str(uploaded)
+        try:
+            asyncio.run(component.async_move_resource_to_block_cache(str(unregistered)))
+        except ui.gr.Error as exc:
+            assert "重新上传" in str(exc)
+        else:
+            raise AssertionError("未登记为本应用上传文件，本次不应读取")
+
+
+def test_linux_upload_worker_denies_ip_sockets():
+    import subprocess
+
+    code = """import errno, socket
+from playtest.upload import _deny_network
+with socket.socket(socket.AF_INET):
+    pass
+_deny_network()
+with socket.socket(socket.AF_UNIX):
+    pass
+for family in (socket.AF_INET, socket.AF_INET6):
+    try:
+        socket.socket(family)
+    except OSError as exc:
+        assert exc.errno == errno.EAFNOSUPPORT, exc
+    else:
+        raise AssertionError('worker can create an IP socket')
+"""
+    result = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, timeout=10)
+    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
+
+
+def test_browser_probe_survives_unreadable_paths():
+    """非 root 容器里探测 /root 会抛 PermissionError，不能让浏览器定位整段崩掉。
+
+    Linux 容器实测：playtest(uid 10001) 访问 /root/.cache/ms-playwright 时
+    pathlib.Path.exists() 抛 PermissionError（Python 3.12 只吞部分 errno），
+    上传试玩因此 100% 失败，报告退化成「试玩中断」。
+    """
+    from unittest.mock import patch
+    from playtest import env
+
+    def boom(self, *, follow_symlinks=True):
+        raise PermissionError(13, "Permission denied", str(self))
+
+    with patch.object(env.pathlib.Path, "exists", boom):
+        assert env.resolve_browser() is None or isinstance(env.resolve_browser(), str)
+
+    with patch.object(env.pathlib.Path, "glob", side_effect=PermissionError(13, "denied")):
+        assert env.resolve_browser() is None or isinstance(env.resolve_browser(), str)
+
+
+def test_browser_probe_finds_playwright_browsers_path():
+    """容器镜像把浏览器装在 PLAYWRIGHT_BROWSERS_PATH，定位必须认它。
+
+    实测布局：chromium-1248/chrome-linux64/chrome 与
+    chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell，
+    旧的 chromium-*/chrome-linux/chrome 模式匹配不到。
+    """
+    import tempfile
+    from unittest.mock import patch
+    from playtest import env
+
+    with tempfile.TemporaryDirectory() as td:
+        base = pathlib.Path(td)
+        shell = base / "chromium_headless_shell-1248" / "chrome-headless-shell-linux64"
+        shell.mkdir(parents=True)
+        binary = shell / "chrome-headless-shell"
+        binary.write_text("#!/bin/sh\n", encoding="utf-8")
+        full = base / "chromium-1248" / "chrome-linux64"
+        full.mkdir(parents=True)
+        chrome = full / "chrome"
+        chrome.write_text("#!/bin/sh\n", encoding="utf-8")
+
+        with patch.dict(os.environ, {"PLAYWRIGHT_BROWSERS_PATH": str(base)}):
+            found = env.resolve_browser()
+        assert found in {str(chrome), str(binary)}, found
+
+
+def test_upload_trial_reaps_chromium_workers():
+    if sys.platform != "linux":
+        print("NOT_RUN test_upload_trial_reaps_chromium_workers requires Linux")
+        return
+
+    def zombie_chrome():
+        found = []
+        for proc in pathlib.Path("/proc").iterdir():
+            if not proc.name.isdigit():
+                continue
+            try:
+                fields = dict(line.split(":", 1) for line in (proc / "status").read_text().splitlines()
+                              if ":" in line)
+            except OSError:
+                continue
+            if "chrome" in fields.get("Name", "").lower() and fields.get("State", "").lstrip().startswith("Z"):
+                found.append(int(proc.name))
+        return found
+
+    before = set(zombie_chrome())
+    result = __import__("playtest.upload", fromlist=["run_upload_trial"]).run_upload_trial(
+        GAMES, GAMES / "index.html")
+    assert not result.error, result
+    assert not (set(zombie_chrome()) - before), "上传试玩结束后遗留 Chromium zombie"
+
+
+def test_upload_worker_timeout_kills_descendants():
+    if sys.platform not in {"linux", "win32"}:
+        print("NOT_RUN test_upload_worker_timeout_kills_descendants requires Linux or Windows")
+        return
+    import ctypes
+    import signal
+    import subprocess
+    import tempfile
+    import time
+    from unittest.mock import patch
+    from playtest import upload
+
+    with tempfile.TemporaryDirectory() as td:
+        base = pathlib.Path(td)
+        package = base / "playtest"
+        package.mkdir()
+        (package / "__init__.py").write_text("", encoding="utf-8")
+        child_pid = base / "child.pid"
+        grandchild_pid = base / "grandchild.pid"
+        if sys.platform == "linux":
+            child_code = (
+                "import pathlib,signal,subprocess,sys,time\n"
+                "def term(*args):\n"
+                " p=subprocess.Popen([sys.executable,'-c',"
+                "'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(30)'], "
+                "start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
+                "stderr=subprocess.DEVNULL)\n"
+                f" pathlib.Path({str(grandchild_pid)!r}).write_text(str(p.pid))\n"
+                " signal.signal(signal.SIGTERM,signal.SIG_IGN)\n"
+                "signal.signal(signal.SIGTERM,term)\n"
+                "time.sleep(30)\n"
+            )
+            child = [sys.executable, "-c", child_code]
+        else:
+            child = ["ping", "-t", "127.0.0.1"]
+        fixture = package / "upload.py"
+        if sys.platform == "linux":
+            spawn = ("child=subprocess.Popen(child, start_new_session=True, "
+                     "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n")
+        else:
+            spawn = ("child=subprocess.Popen(child, creationflags="
+                     "subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP, "
+                     "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n")
+        fixture.write_text(
+            "import pathlib,subprocess,time\n"
+            f"child={child!r}\n"
+            f"{spawn}"
+            f"pathlib.Path({str(child_pid)!r}).write_text(str(child.pid))\n"
+            "time.sleep(30)\n", encoding="utf-8")
+
+        def child_alive(pid):
+            if sys.platform == "linux":
+                status = pathlib.Path(f"/proc/{pid}/status")
+                if not status.exists():
+                    return False
+                state = next((line.split(":", 1)[1].strip() for line in status.read_text().splitlines()
+                              if line.startswith("State:")), "")
+                return not state.startswith("Z")
+            import ctypes.wintypes
+            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
+            kernel.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
+            kernel.OpenProcess.restype = ctypes.wintypes.HANDLE
+            kernel.GetExitCodeProcess.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(ctypes.wintypes.DWORD)]
+            kernel.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
+            handle = kernel.OpenProcess(0x1000, False, pid)
+            if not handle:
+                return ctypes.get_last_error() != 87
+            code = ctypes.wintypes.DWORD()
+            ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
+            kernel.CloseHandle(handle)
+            return not ok or code.value == 259
+
+        try:
+            with patch.object(upload, "__file__", str(fixture)):
+                try:
+                    upload._run_worker(["trial"], 1)
+                except subprocess.TimeoutExpired:
+                    pass
+                else:
+                    raise AssertionError("超时夹具必须触发 TimeoutExpired")
+            pid = int(child_pid.read_text())
+            pids = [pid]
+            if sys.platform == "linux" and grandchild_pid.exists():
+                pids.append(int(grandchild_pid.read_text()))
+            for _ in range(30):
+                if all(not child_alive(item) for item in pids):
+                    break
+                time.sleep(0.1)
+            for item in pids:
+                assert not child_alive(item), f"{sys.platform} worker 超时后仍留下存活后代进程 pid={item}"
+                if sys.platform == "linux":
+                    status = pathlib.Path(f"/proc/{item}/status")
+                    state = next((line.split(":", 1)[1].strip() for line in status.read_text().splitlines()
+                                  if line.startswith("State:")), "") if status.exists() else ""
+                    assert not state.startswith("Z"), f"linux worker 超时后留下未回收 zombie 后代 pid={item}"
+        finally:
+            for pid_file in (child_pid, grandchild_pid):
+                if not pid_file.exists():
+                    continue
+                pid = int(pid_file.read_text())
+                if sys.platform == "linux":
+                    try:
+                        os.killpg(os.getpgid(pid), signal.SIGKILL)
+                    except (ProcessLookupError, PermissionError):
+                        pass
+                else:
+                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
+                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
+
+
+def test_windows_upload_worker_cleans_descendants_when_worker_exits():
+    if sys.platform != "win32":
+        print("NOT_RUN test_windows_upload_worker_cleans_descendants_when_worker_exits requires Windows")
+        return
+    import ctypes
+    import ctypes.wintypes
+    import subprocess
+    import tempfile
+    import time
+    from unittest.mock import patch
+    from playtest import upload
+
+    with tempfile.TemporaryDirectory() as td:
+        base = pathlib.Path(td)
+        package = base / "playtest"
+        package.mkdir()
+        (package / "__init__.py").write_text("", encoding="utf-8")
+        child_pid = base / "child.pid"
+        fixture = package / "upload.py"
+        fixture.write_text(
+            "import pathlib,subprocess\n"
+            "child=subprocess.Popen(['ping','-t','127.0.0.1'], creationflags="
+            "subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP, "
+            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
+            f"pathlib.Path({str(child_pid)!r}).write_text(str(child.pid))\n", encoding="utf-8")
+
+        def child_alive(pid):
+            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
+            kernel.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
+            kernel.OpenProcess.restype = ctypes.wintypes.HANDLE
+            kernel.GetExitCodeProcess.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(ctypes.wintypes.DWORD)]
+            kernel.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
+            handle = kernel.OpenProcess(0x1000, False, pid)
+            if not handle:
+                return ctypes.get_last_error() != 87
+            code = ctypes.wintypes.DWORD()
+            ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
+            kernel.CloseHandle(handle)
+            return not ok or code.value == 259
+
+        try:
+            with patch.object(upload, "__file__", str(fixture)):
+                upload._run_worker(["trial"], 2)
+            pid = int(child_pid.read_text())
+            for _ in range(30):
+                if not child_alive(pid):
+                    break
+                time.sleep(0.1)
+            assert not child_alive(pid), f"win32 worker 正常退出后仍留下存活后代进程 pid={pid}"
+        finally:
+            if child_pid.exists():
+                subprocess.run(["taskkill", "/PID", child_pid.read_text(), "/T", "/F"],
+                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
+
+
+def test_linux_upload_worker_subreaper_failure_aborts():
+    if sys.platform != "linux":
+        print("NOT_RUN test_linux_upload_worker_subreaper_failure_aborts requires Linux")
+        return
+    import ctypes
+    import errno
+    from unittest.mock import patch
+    from playtest import upload
+
+    class RejectingLibc:
+        def prctl(self, *args):
+            ctypes.set_errno(errno.EPERM)
+            return -1
+
+    with patch.object(upload.ctypes, "CDLL", return_value=RejectingLibc()):
+        try:
+            upload._set_subreaper()
+        except OSError as exc:
+            assert exc.errno == errno.EPERM
+        else:
+            raise AssertionError("subreaper 设置失败必须中止，不能继续无回收保障的试玩")
+
+
+def test_linux_upload_worker_filter_failure_aborts():
+    if sys.platform != "linux":
+        print("NOT_RUN test_linux_upload_worker_filter_failure_aborts requires Linux")
+        return
+    from unittest.mock import Mock, patch
+    from playtest import upload
+
+    lib = Mock()
+    lib.seccomp_init.return_value = None
+    with patch.object(upload.ctypes, "CDLL", return_value=lib):
+        try:
+            upload._deny_network()
+        except OSError as exc:
+            assert "initialize" in str(exc)
+        else:
+            raise AssertionError("网络过滤初始化失败必须中止，不能退回无隔离试玩")
+
+
+def test_download_guard_rejects_gradio_slash_file_route():
+    import asyncio
+    import tempfile
+    from playtest import ui
+
+    with tempfile.TemporaryDirectory() as td:
+        root = pathlib.Path(td)
+        uploaded = root / "private-upload.html"
+        uploaded.write_text("private", encoding="utf-8")
+        allowed_root = root / "packs"
+        allowed_root.mkdir()
+        allowed = allowed_root / "pack.json"
+        allowed.write_text("{}", encoding="utf-8")
+        calls = []
+
+        async def app(scope, receive, send):
+            calls.append(scope["path"])
+            await send({"type": "http.response.start", "status": 200, "headers": []})
+            await send({"type": "http.response.body", "body": b"ok"})
+
+        async def receive():
+            return {"type": "http.request", "body": b"", "more_body": False}
+
+        async def exercise(path):
+            messages = []
+            scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
+                     "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
+                     "root_path": "", "query_string": b"", "headers": [], "client": ("127.0.0.1", 1),
+                     "server": ("127.0.0.1", 7860)}
+            async def send(message):
+                messages.append(message)
+            await ui._DownloadGuard(app, (allowed_root,))(scope, receive, send)
+            return next(m["status"] for m in messages if m["type"] == "http.response.start")
+
+        assert asyncio.run(exercise(f"/file/{uploaded}")) == 403
+        assert not calls
+        assert asyncio.run(exercise(f"/gradio_api/file={allowed}")) == 200
+        assert calls == [f"/gradio_api/file={allowed}"]
+
+
+def test_replay_rejects_urls_outside_bundled_games():
+    import json
+    import tempfile
+    from unittest.mock import patch
+    from playtest import ui
+
+    pack = {"schema": "gspp/repro/1", "game": {"url": ""},
+            "initial_state": {"seed": 1, "hash": "sha256:x"},
+            "actions": [{"action": "click", "hash_after": "sha256:y"}],
+            "defect": {"signature": "x", "kind": "deadend"}}
+    with tempfile.TemporaryDirectory() as td:
+        path = pathlib.Path(td) / "pack.json"
+        for url in ("http://127.0.0.1:7860/internal", "file:///etc/passwd", "data:text/html,probe"):
+            pack["game"]["url"] = url
+            path.write_text(json.dumps(pack), encoding="utf-8")
+            with patch.object(ui, "_pw", side_effect=AssertionError("危险 URL 不应进入浏览器")):
+                md, note = ui.do_replay(str(path), "")
+            assert "演示游戏目录" in md, md
+            assert json.loads(note).get("skipped") is True
+
+
+def test_replay_timeout_wording_is_cooperative_not_hard_deadline():
+    import tempfile
+    from unittest.mock import patch
+    from playtest import ui
+
+    pack = {"schema": "gspp/repro/1",
+            "game": {"url": (ui.GAMES_DIR / "2048" / "index.html").as_uri()},
+            "initial_state": {"seed": 1, "hash": "sha256:x"},
+            "actions": [{"action": "click", "hash_after": "sha256:y"}],
+            "defect": {"signature": "x", "kind": "deadend"}}
+    verification = {"replayed": False, "timed_out": True, "timeout_seconds": 120,
+                    "initial_hash_matched": True, "steps_matched": 0,
+                    "steps_total": 1, "mismatch": None}
+    with tempfile.TemporaryDirectory() as td:
+        path = pathlib.Path(td) / "pack.json"
+        path.write_text(json.dumps(pack), encoding="utf-8")
+        with patch.object(ui, "_pw", return_value=verification):
+            md, note = ui.do_replay(str(path), "")
+    assert "回放超过 120 秒预算，动作循环已停止" in md
+    assert "初始化或单步调用可能超过该预算" in md
+    assert "这份记录未完成验证" in md
+    assert "总回放时间" not in md and "已中止" not in md
+    assert json.loads(note)["timed_out"] is True
+
+
+def test_replay_total_deadline_stops_remaining_actions():
+    from types import SimpleNamespace
+    from unittest.mock import patch
+    from playtest.trace import replay
+
+    class ClockEnv:
+        def reset(self, seed, fresh_storage=False):
+            self.frame = 0
+            return self.read()
+
+        def read(self):
+            return SimpleNamespace(frame=self.frame, hash="sha256:start", over=False, win=False,
+                                   errors=0, violations=[])
+
+        def step(self, action):
+            self.calls.append(action)
+            self.frame += 1
+            return self.read()
+
+        def _advance(self, frames):
+            self.frame += frames
+
+        calls = []
+
+    env = ClockEnv()
+    env.calls = []
+    calls = env.calls
+    pack = {
+        "initial_state": {"seed": 1, "frame": 0, "hash": "sha256:start"},
+        "actions": [
+            {"action": "first", "frame": 1, "hash_after": "sha256:start"},
+            {"action": "second", "frame": 2, "hash_after": "sha256:start"},
+        ],
+    }
+    with patch("playtest.trace.time.monotonic", side_effect=[0, 0, 0, 121]):
+        result = replay(env, pack)
+    assert calls == ["first"]
+    assert result["replayed"] is False and result["timed_out"] is True
+    assert result["steps_matched"] == 0 and result["steps_total"] == 2
+    claim = result["determinism_class"]["claim"]
+    assert "初始化" in claim and "动作边界" in claim and "单步调用" in claim
+
+
+def test_replay_initialization_exhausts_budget_before_any_action():
+    from types import SimpleNamespace
+    from unittest.mock import patch
+    from playtest.trace import replay
+
+    clock = SimpleNamespace(now=0)
+
+    class SlowResetEnv:
+        def __init__(self):
+            self.calls = []
+
+        def reset(self, seed, fresh_storage=False):
+            self.calls.append("reset")
+            clock.now = 121
+            return self.read()
+
+        def read(self):
+            return SimpleNamespace(frame=0, hash="sha256:start")
+
+        def step(self, action):
+            self.calls.append(action)
+            return self.read()
+
+    env = SlowResetEnv()
+    pack = {"initial_state": {"seed": 1, "hash": "sha256:start"},
+            "actions": [{"action": "first", "hash_after": "sha256:start"}]}
+    with patch("playtest.trace.time.monotonic", side_effect=lambda: clock.now):
+        result = replay(env, pack)
+    assert env.calls == ["reset"]
+    assert result["timed_out"] is True and result["replayed"] is False
+    assert result["steps_matched"] == 0 and result["steps_total"] == 1
+
+
+def test_replay_pack_limits_reject_resource_exhaustion():
+    import json
+    import tempfile
+    from unittest.mock import patch
+    from playtest import ui
+    from playtest.trace import PackValidationError, validate_pack
+
+    pack = {"schema": "gspp/repro/1", "game": {"url": (ui.GAMES_DIR / "2048" / "index.html").as_uri()},
+            "initial_state": {"seed": 1, "frame": 0, "hash": "sha256:x"},
+            "actions": [{"action": "click", "frame": 0, "hash_after": "sha256:y"}],
+            "defect": {"signature": "x", "kind": "deadend"}}
+    validate_pack(pack)
+    too_many = json.loads(json.dumps(pack))
+    too_many["actions"] *= 1001
+    try:
+        validate_pack(too_many)
+    except PackValidationError as exc:
+        assert "1000" in str(exc)
+    else:
+        raise AssertionError("超量动作必须拒绝")
+    huge_frame = json.loads(json.dumps(pack))
+    huge_frame["actions"][0]["frame"] = 100_001
+    try:
+        validate_pack(huge_frame)
+    except PackValidationError as exc:
+        assert "100000" in str(exc)
+    else:
+        raise AssertionError("超量帧推进必须拒绝")
+    with tempfile.TemporaryDirectory() as td:
+        path = pathlib.Path(td) / "pack.json"
+        path.write_text(json.dumps(pack), encoding="utf-8")
+        with patch.object(ui, "_pw", side_effect=AssertionError("超量粘贴包不应进入浏览器")):
+            md, note = ui.do_replay(None, "x" * 1_000_001)
+        assert "1MB" in md
+        assert json.loads(note).get("skipped") is True
+
+
+def test_gradio_cache_expiry_and_shutdown_delete_uploads():
+    import datetime
+    import tempfile
+    from unittest.mock import patch
+    from gradio.route_utils import delete_files_created_by_app
+    from playtest import ui
+
+    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GRADIO_TEMP_DIR": tmp}):
+        demo = ui.build()
+        sample = pathlib.Path(tmp) / "uploaded.html"
+        sample.write_text("<button>Mine</button>", encoding="utf-8")
+        demo.upload_file_set.add(sample)
+        real_datetime = datetime.datetime
+
+        class FutureDateTime(real_datetime):
+            @classmethod
+            def now(cls, tz=None):
+                return real_datetime.now(tz) + datetime.timedelta(hours=2)
+
+        with patch("gradio.route_utils.datetime", FutureDateTime):
+            delete_files_created_by_app(demo, 1800)
+        assert not sample.exists() and sample not in demo.upload_file_set
+
+        closing = pathlib.Path(tmp) / "closing.html"
+        closing.write_text("<button>Closing</button>", encoding="utf-8")
+        demo.upload_file_set.add(closing)
+        delete_files_created_by_app(demo, None)
+        assert not closing.exists() and closing not in demo.upload_file_set
+
+
 if __name__ == "__main__":
     for name, fn in list(globals().items()):
-        if name.startswith("test_"):
-            fn()
-            print("PASS", name)
+        if not name.startswith("test_"):
+            continue
+        linux_only = {
+            "test_linux_upload_worker_denies_ip_sockets",
+            "test_upload_trial_reaps_chromium_workers",
+            "test_linux_upload_worker_subreaper_failure_aborts",
+            "test_linux_upload_worker_filter_failure_aborts",
+        }
+        windows_only = {"test_windows_upload_worker_cleans_descendants_when_worker_exits"}
+        if name in windows_only and sys.platform != "win32":
+            print("NOT_RUN", name, "requires Windows")
+            continue
+        if name in linux_only and sys.platform != "linux":
+            print("NOT_RUN", name, "requires Linux")
+            continue
+        if name == "test_upload_worker_timeout_kills_descendants" and sys.platform not in {"linux", "win32"}:
+            print("NOT_RUN", name, "requires Linux or Windows")
+            continue
+        fn()
+        print("PASS", name)
     print("m10_analyze: PASS")
\ No newline at end of file
diff --git a/tests/m2_fix.py b/tests/m2_fix.py
index e629846..4dc04f9 100644
--- a/tests/m2_fix.py
+++ b/tests/m2_fix.py
@@ -53,17 +53,17 @@ srcs = stage_sources(GAME_DIR, WORK / "s1")
 check("源文件被复制而非原地改", "index.html" in srcs, str(list(srcs)))
 
 for label, patch in [
     ("锚点 0 次", {"path": "index.html", "old": "这一行在本文件里不存在", "new": "x"}),
     ("锚点 2 次", {"path": "index.html", "old": "G.platforms[G.idx + 1]", "new": "G.platforms[G.idx + 2]"}),
     ("空操作", {"path": "index.html", "old": GAP_LINE, "new": GAP_LINE}),
 ]:
     try:
-        apply_patch(WORK / "s1", patch)
+        apply_patch(WORK / "s1", patch, set(srcs))
         check(f"{label} 被拒", False, "竟然通过了")
     except (ValueError, FileNotFoundError) as e:
         check(f"{label} 被拒", True, str(e)[:70])
 
 print("== 2. 真补丁：缺陷消失 ==")
 res = fix(GAME_DIR, pack, ManualProposer({"path": "index.html", "old": GAP_LINE, "new": FIXED_LINE}), WORK)
 check("修复闭环 ok", res.ok, "; ".join(res.notes))
 print("     回归:", json.dumps(res.regression, ensure_ascii=False))

--- untracked file: playtest/upload.py ---
diff --git a/playtest/upload.py b/playtest/upload.py
new file mode 100644
index 0000000..1b8e80c
--- /dev/null
+++ b/playtest/upload.py
@@ -0,0 +1,580 @@
+from __future__ import annotations
+
+import ctypes
+import errno
+import http.client
+import ipaddress
+import json
+import mimetypes
+import os
+import shutil
+import socket
+import ssl
+import stat
+import subprocess
+import sys
+import tempfile
+import time
+import zipfile
+import zlib
+from pathlib import Path, PureWindowsPath
+from types import SimpleNamespace
+from urllib.parse import quote, unquote, urlsplit
+
+HTML_LIMIT = 5_000_000
+ZIP_LIMIT = 20_000_000
+URL_LIMIT = 2_000_000
+ORIGIN = "https://playtest-upload.invalid"
+_CREATE_SUSPENDED = 0x00000004
+_WORKER_ENV = frozenset({
+    "APPDATA", "HOME", "LANG", "LC_ALL", "LOCALAPPDATA", "PATH", "PLAYTEST_BROWSER",
+    "PLAYWRIGHT_BROWSERS_PATH", "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMDRIVE",
+    "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "WINDIR", "XDG_CACHE_HOME",
+    "XDG_RUNTIME_DIR",
+})
+
+
+class UploadError(ValueError):
+    pass
+
+
+def stage_upload(source: Path, root: Path) -> None:
+    suffix = source.suffix.lower()
+    if suffix not in {".html", ".zip"}:
+        raise UploadError("请上传 HTML 或 ZIP 文件。")
+    if suffix == ".html":
+        with source.open("rb") as stream:
+            contents = stream.read(HTML_LIMIT + 1)
+        if len(contents) > HTML_LIMIT:
+            raise UploadError("HTML 文件超过 5MB，已拒绝。")
+        (root / "index.html").write_bytes(contents)
+        return
+
+    if source.stat().st_size > ZIP_LIMIT:
+        raise UploadError("ZIP 文件超过 20MB，已拒绝。")
+    try:
+        result = _run_worker(["unpack", str(source.resolve()), str(root.resolve())], 10)
+    except subprocess.TimeoutExpired as exc:
+        raise UploadError("ZIP 解包超时，请减少文件数量和大小后重试。") from exc
+    if result.returncode == 3:
+        raise UploadError(result.stdout.decode("utf-8"))
+    if result.returncode:
+        raise UploadError("无法解包 ZIP，请检查压缩包并重新上传。")
+
+
+def _unpack_zip(source: Path, root: Path) -> None:
+    if sys.platform == "linux":
+        import resource
+
+        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
+        limit = min(n for n in (soft, hard, 384 * 1024 * 1024) if n != resource.RLIM_INFINITY)
+        resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
+    try:
+        with zipfile.ZipFile(source) as archive:
+            members = archive.infolist()
+            if len(members) > 1024:
+                raise UploadError("ZIP 条目超过 1024 项，请只打包游戏所需的文件。")
+            if sum(item.file_size for item in members) > ZIP_LIMIT:
+                raise UploadError("ZIP 解压后超过 20MB，已拒绝。")
+            for item in members:
+                if item.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
+                    raise UploadError("ZIP 仅支持不压缩或 Deflate，请重新打包。")
+                name = item.orig_filename
+                parts = name.rstrip("/").split("/")
+                if (any(ch in name for ch in '\\:<>|?*"') or any(ord(ch) < 32 for ch in name) or
+                        any(part in {"", ".", ".."} or part.endswith((" ", ".")) or
+                            PureWindowsPath(part).is_reserved() for part in parts)):
+                    raise UploadError("ZIP 含越界或无效路径，已拒绝。")
+                kind = stat.S_IFMT(item.external_attr >> 16)
+                if kind not in {0, stat.S_IFDIR, stat.S_IFREG}:
+                    raise UploadError("ZIP 含链接或特殊文件，已拒绝。")
+                dest = root.joinpath(*parts)
+                if item.is_dir():
+                    dest.mkdir(parents=True, exist_ok=True)
+                else:
+                    dest.parent.mkdir(parents=True, exist_ok=True)
+                    with archive.open(item) as src, dest.open("xb") as dst:
+                        shutil.copyfileobj(src, dst)
+    except MemoryError as exc:
+        raise UploadError("ZIP 解包超出内存预算，请缩小压缩包后重试。") from exc
+    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError, zlib.error) as exc:
+        raise UploadError("无法读取 ZIP，请重新打包并确认文件未加密。") from exc
+
+
+def entry_point(root: Path) -> Path:
+    index = root / "index.html"
+    if index.is_file():
+        return index
+    nested = [p for p in root.rglob("index.html") if p.is_file()]
+    if len(nested) == 1:
+        return nested[0]
+    if nested:
+        raise UploadError("ZIP 包内有多个 index.html，请把游戏入口放在压缩包根目录。")
+    raise UploadError("上传内容里找不到 index.html。")
+
+
+def _public_target(url: str) -> tuple[str, str, int, str]:
+    if not url.startswith(("http://", "https://")):
+        raise UploadError("URL 须以 http:// 或 https:// 开头。")
+    if len(url) > 2048 or "\\" in url or any(ord(c) < 33 or ord(c) == 127 for c in url):
+        raise UploadError("URL 格式不合法。")
+    try:
+        parsed = urlsplit(url)
+        host = (parsed.hostname or "").encode("idna").decode("ascii")
+        port = parsed.port
+    except ValueError as exc:
+        raise UploadError("URL 格式不合法。") from exc
+    if parsed.username is not None or parsed.password is not None:
+        raise UploadError("URL 不得包含登录凭据。")
+    if not host or "%" in host:
+        raise UploadError("URL 格式不合法。")
+    default_port = 443 if parsed.scheme == "https" else 80
+    if port is not None and port != default_port:
+        raise UploadError("URL 仅支持 HTTP 和 HTTPS 的默认端口。")
+    target = quote(parsed.path or "/", safe="/%!$&'()*+,;=:@-._~")
+    if parsed.query:
+        target += "?" + quote(parsed.query, safe="/%?!$&'()*+,;=:@-._~[]")
+    return parsed.scheme, host, default_port, target
+
+
+def _direct_response(url: str) -> bytes:
+    scheme, host, port, target = _public_target(url)
+    connection = None
+    try:
+        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
+        if not addresses:
+            raise UploadError("无法解析游戏 URL；也可直接上传 HTML 或 ZIP。")
+        for _, _, _, _, addr in addresses:
+            ip = ipaddress.ip_address(addr[0])
+            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
+                ip = ip.ipv4_mapped
+            if (not ip.is_global or ip.is_multicast or ip.is_reserved or
+                    getattr(ip, "is_site_local", False)):
+                raise UploadError("URL 指向内网/回环/保留地址，已拒绝（仅支持公网游戏）。")
+
+        tls = ssl.create_default_context() if scheme == "https" else None
+        for family, socktype, proto, _, addr in addresses:
+            sock = socket.socket(family, socktype, proto)
+            try:
+                sock.settimeout(5)
+                sock.connect(addr)
+                if tls is not None:
+                    sock = tls.wrap_socket(sock, server_hostname=host)
+                break
+            except OSError:
+                sock.close()
+        else:
+            raise UploadError("抓取 URL 失败，建议直接上传 HTML 或 ZIP。")
+
+        connection = http.client.HTTPConnection(host, port, timeout=5)
+        connection.sock = sock
+        connection.request("GET", target, headers={"User-Agent": "PlayTest-Analyzer", "Connection": "close"})
+        with connection.getresponse() as response:
+            if 300 <= response.status < 400:
+                raise UploadError("游戏 URL 有跳转，请使用直接返回 HTML 的地址或上传文件。")
+            if response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity":
+                raise UploadError("抓取 URL 失败，请使用直接返回 HTML 的公开地址或上传文件。")
+            data = response.read(URL_LIMIT + 1)
+        if len(data) > URL_LIMIT:
+            raise UploadError("页面超过 2MB，已拒绝。")
+        return data
+    except (OSError, http.client.HTTPException) as exc:
+        raise UploadError("抓取 URL 失败，建议直接上传 HTML 或 ZIP。") from exc
+    finally:
+        if connection is not None:
+            connection.close()
+
+
+def _linux_worker_tree(worker_pid: int) -> tuple[set[int], set[int]]:
+    parents = {}
+    for proc in Path("/proc").iterdir():
+        if not proc.name.isdigit():
+            continue
+        try:
+            for line in (proc / "status").read_text().splitlines():
+                if line.startswith("PPid:"):
+                    parents[int(proc.name)] = int(line.split()[1])
+                    break
+        except (OSError, ValueError):
+            continue
+    descendants = set()
+    frontier = [worker_pid]
+    while frontier:
+        parent = frontier.pop()
+        for pid, ppid in parents.items():
+            if ppid == parent and pid not in descendants:
+                descendants.add(pid)
+                frontier.append(pid)
+    groups = {worker_pid}
+    for pid in descendants | {worker_pid}:
+        try:
+            group = os.getpgid(pid)
+        except ProcessLookupError:
+            continue
+        if group > 1 and group != os.getpgrp() and (group == worker_pid or group in descendants):
+            groups.add(group)
+    return groups, descendants
+
+
+def _signal_linux_worker(worker_pid: int, sig: int, tree: tuple[set[int], set[int]] | None = None) -> None:
+    groups, descendants = tree if tree is not None else _linux_worker_tree(worker_pid)
+    for pid in groups | descendants:
+        try:
+            if pid in groups:
+                os.killpg(pid, sig)
+            else:
+                os.kill(pid, sig)
+        except ProcessLookupError:
+            pass
+
+
+class _WindowsWorkerJob:
+    def __init__(self):
+        import ctypes.wintypes
+
+        class IoCounters(ctypes.Structure):
+            _fields_ = [(name, ctypes.c_ulonglong) for name in (
+                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
+                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
+            )]
+
+        class BasicLimit(ctypes.Structure):
+            _fields_ = [
+                ("PerProcessUserTimeLimit", ctypes.c_longlong),
+                ("PerJobUserTimeLimit", ctypes.c_longlong),
+                ("LimitFlags", ctypes.wintypes.DWORD),
+                ("MinimumWorkingSetSize", ctypes.c_size_t),
+                ("MaximumWorkingSetSize", ctypes.c_size_t),
+                ("ActiveProcessLimit", ctypes.wintypes.DWORD),
+                ("Affinity", ctypes.c_size_t),
+                ("PriorityClass", ctypes.wintypes.DWORD),
+                ("SchedulingClass", ctypes.wintypes.DWORD),
+            ]
+
+        class ExtendedLimit(ctypes.Structure):
+            _fields_ = [("BasicLimitInformation", BasicLimit), ("IoInfo", IoCounters),
+                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
+                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
+
+        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
+        self._kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
+        self._kernel.CreateJobObjectW.restype = ctypes.wintypes.HANDLE
+        self._kernel.SetInformationJobObject.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_int,
+                                                       ctypes.c_void_p, ctypes.wintypes.DWORD]
+        self._kernel.SetInformationJobObject.restype = ctypes.wintypes.BOOL
+        self._kernel.AssignProcessToJobObject.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.HANDLE]
+        self._kernel.AssignProcessToJobObject.restype = ctypes.wintypes.BOOL
+        self._kernel.TerminateJobObject.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.UINT]
+        self._kernel.TerminateJobObject.restype = ctypes.wintypes.BOOL
+        self._kernel.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
+        self._kernel.CloseHandle.restype = ctypes.wintypes.BOOL
+        self._kernel.CreateToolhelp32Snapshot.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.DWORD]
+        self._kernel.CreateToolhelp32Snapshot.restype = ctypes.wintypes.HANDLE
+        self._kernel.Thread32First.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p]
+        self._kernel.Thread32First.restype = ctypes.wintypes.BOOL
+        self._kernel.Thread32Next.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p]
+        self._kernel.Thread32Next.restype = ctypes.wintypes.BOOL
+        self._kernel.OpenThread.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
+        self._kernel.OpenThread.restype = ctypes.wintypes.HANDLE
+        self._kernel.ResumeThread.argtypes = [ctypes.wintypes.HANDLE]
+        self._kernel.ResumeThread.restype = ctypes.wintypes.DWORD
+        self.handle = self._kernel.CreateJobObjectW(None, None)
+        if not self.handle:
+            raise OSError(ctypes.get_last_error(), "无法创建上传 worker Job Object")
+        info = ExtendedLimit()
+        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
+        if not self._kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
+            error = ctypes.get_last_error()
+            self.close()
+            raise OSError(error, "无法配置上传 worker Job Object")
+
+    def assign(self, process) -> None:
+        if not self._kernel.AssignProcessToJobObject(self.handle, int(process._handle)):
+            raise OSError(ctypes.get_last_error(), "无法将上传 worker 加入 Job Object")
+
+    def resume(self, process) -> None:
+        import ctypes.wintypes
+
+        class ThreadEntry(ctypes.Structure):
+            _fields_ = [("dwSize", ctypes.wintypes.DWORD), ("cntUsage", ctypes.wintypes.DWORD),
+                        ("th32ThreadID", ctypes.wintypes.DWORD),
+                        ("th32OwnerProcessID", ctypes.wintypes.DWORD),
+                        ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long),
+                        ("dwFlags", ctypes.wintypes.DWORD)]
+
+        snapshot = self._kernel.CreateToolhelp32Snapshot(4, 0)  # TH32CS_SNAPTHREAD
+        if snapshot == ctypes.c_void_p(-1).value:
+            raise OSError(ctypes.get_last_error(), "无法枚举上传 worker 线程")
+        entry = ThreadEntry()
+        entry.dwSize = ctypes.sizeof(entry)
+        resumed = False
+        try:
+            ok = self._kernel.Thread32First(snapshot, ctypes.byref(entry))
+            while ok:
+                if entry.th32OwnerProcessID == process.pid:
+                    thread = self._kernel.OpenThread(2, False, entry.th32ThreadID)  # THREAD_SUSPEND_RESUME
+                    if thread:
+                        try:
+                            if self._kernel.ResumeThread(thread) != 0xFFFFFFFF:
+                                resumed = True
+                        finally:
+                            self._kernel.CloseHandle(thread)
+                ok = self._kernel.Thread32Next(snapshot, ctypes.byref(entry))
+        finally:
+            self._kernel.CloseHandle(snapshot)
+        if not resumed:
+            raise OSError("无法恢复上传 worker 线程")
+
+    def terminate(self) -> None:
+        if not self._kernel.TerminateJobObject(self.handle, 1):
+            raise OSError(ctypes.get_last_error(), "无法终止上传 worker Job Object")
+
+    def close(self) -> None:
+        if self.handle:
+            self._kernel.CloseHandle(self.handle)
+            self.handle = None
+
+
+def _run_worker(args: list[str], timeout: int, data: bytes = b"") -> subprocess.CompletedProcess:
+    env = {key: value for key, value in os.environ.items() if key.upper() in _WORKER_ENV}
+    env["PYTHONUTF8"] = "1"
+    command = [sys.executable, "-B", "-m", "playtest.upload", *args]
+    # Playwright's driver closes its browsers on stdin EOF; its descendants must not keep a capture pipe open.
+    with tempfile.TemporaryFile() as stdout:
+        if sys.platform == "linux":
+            proc = subprocess.Popen(command, cwd=Path(__file__).resolve().parent.parent,
+                                    stdin=subprocess.PIPE, stdout=stdout, stderr=subprocess.DEVNULL,
+                                    env=env, start_new_session=True)
+            try:
+                proc.communicate(input=data, timeout=timeout)
+            except subprocess.TimeoutExpired:
+                import signal
+
+                tree = (set(), set())
+                for _ in range(3):
+                    fresh = _linux_worker_tree(proc.pid)
+                    merged = (tree[0] | fresh[0], tree[1] | fresh[1])
+                    _signal_linux_worker(proc.pid, signal.SIGSTOP, merged)
+                    if fresh[0] <= tree[0] and fresh[1] <= tree[1]:
+                        tree = merged
+                        break
+                    tree = merged
+                _signal_linux_worker(proc.pid, signal.SIGTERM, tree)
+                _signal_linux_worker(proc.pid, signal.SIGKILL, tree)
+                proc.communicate()
+                raise
+        elif sys.platform == "win32":
+            job = _WindowsWorkerJob()
+            proc = None
+            try:
+                proc = subprocess.Popen(command, cwd=Path(__file__).resolve().parent.parent,
+                                        stdin=subprocess.PIPE, stdout=stdout, stderr=subprocess.DEVNULL,
+                                        env=env, creationflags=_CREATE_SUSPENDED)
+                try:
+                    job.assign(proc)
+                except OSError:
+                    proc.kill()
+                    proc.wait()
+                    raise
+                try:
+                    job.resume(proc)
+                except OSError:
+                    job.terminate()
+                    proc.wait()
+                    raise
+                try:
+                    proc.communicate(input=data, timeout=timeout)
+                except subprocess.TimeoutExpired:
+                    job.terminate()
+                    proc.communicate()
+                    raise
+            finally:
+                if proc is not None and proc.poll() is None:
+                    proc.kill()
+                    proc.wait()
+                job.close()
+        else:
+            raise OSError(f"上传 worker 不支持平台 {sys.platform}")
+        stdout.seek(0)
+        proc.stdout = stdout.read(URL_LIMIT + 1)
+    return proc
+
+
+def _set_subreaper() -> None:
+    if sys.platform != "linux":
+        return
+    libc = ctypes.CDLL(None, use_errno=True)
+    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
+        error = ctypes.get_errno()
+        raise OSError(error, os.strerror(error))
+
+
+def _reap_children() -> None:
+    if sys.platform != "linux":
+        return
+    deadline = time.monotonic() + 2
+    while True:
+        try:
+            pid, _ = os.waitpid(-1, os.WNOHANG)
+        except ChildProcessError:
+            return
+        if pid == 0:
+            if time.monotonic() >= deadline:
+                return
+            time.sleep(0.02)
+
+
+def _deny_network() -> None:
+    if sys.platform != "linux":
+        return
+
+    class ArgComparison(ctypes.Structure):
+        _fields_ = [("arg", ctypes.c_uint), ("op", ctypes.c_int),
+                    ("datum_a", ctypes.c_uint64), ("datum_b", ctypes.c_uint64)]
+
+    lib = ctypes.CDLL("libseccomp.so.2")
+    lib.seccomp_init.argtypes = [ctypes.c_uint32]
+    lib.seccomp_init.restype = ctypes.c_void_p
+    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
+    lib.seccomp_rule_add_array.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int,
+                                           ctypes.c_uint, ctypes.POINTER(ArgComparison)]
+    lib.seccomp_load.argtypes = [ctypes.c_void_p]
+    lib.seccomp_release.argtypes = [ctypes.c_void_p]
+    lib.seccomp_release.restype = None
+    allow, deny = 0x7FFF0000, 0x00050000  # SCMP_ACT_ALLOW / SCMP_ACT_ERRNO
+    ctx = lib.seccomp_init(allow)
+    if not ctx:
+        raise OSError("Could not initialize the upload network filter")
+    try:
+        def add(name: bytes, code: int, cmp: ArgComparison | None = None) -> None:
+            syscall = lib.seccomp_syscall_resolve_name(name)
+            if syscall == -1 or lib.seccomp_rule_add_array(
+                ctx, deny | code, syscall, int(cmp is not None), ctypes.byref(cmp) if cmp is not None else None
+            ) < 0:
+                raise OSError("Could not configure the upload network filter")
+
+        for name in (b"socket", b"socketpair"):
+            add(name, errno.EAFNOSUPPORT, ArgComparison(0, 1, socket.AF_UNIX, 0))  # SCMP_CMP_NE
+        for name in (b"io_uring_setup", b"io_uring_enter", b"io_uring_register"):
+            add(name, errno.ENOSYS)
+        if lib.seccomp_load(ctx) < 0:
+            raise OSError("Could not activate the upload network filter")
+    finally:
+        lib.seccomp_release(ctx)
+
+
+def fetch_public_html(url: str) -> bytes:
+    _public_target(url)
+    try:
+        result = _run_worker(["fetch"], 20, url.encode("utf-8"))
+    except (subprocess.TimeoutExpired, OSError) as exc:
+        raise UploadError("抓取 URL 超时或不可用，建议直接上传 HTML 或 ZIP。") from exc
+    if result.returncode == 3:
+        raise UploadError(result.stdout.decode("utf-8"))
+    if result.returncode != 0:
+        raise UploadError("抓取 URL 失败，建议直接上传 HTML 或 ZIP。")
+    return result.stdout
+
+
+class UploadSite:
+    def __init__(self, root: Path):
+        self.files = {"/" + p.relative_to(root).as_posix(): p
+                      for p in root.rglob("*") if p.is_file()}
+        self.misses: set[str] = set()
+        self.resources_blocked = False
+        self.csp = (
+            "default-src 'self' data: blob:; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; "
+            "style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-src 'self'; "
+            "object-src 'none'; base-uri 'none'; form-action 'none'; worker-src 'none'"
+        )
+
+    def attach(self, context) -> None:
+        context.route("**/*", self._route)
+        context.route_web_socket("**/*", self._close_websocket)
+        context.on("requestfailed", self._request_failed)
+
+    def _close_websocket(self, ws) -> None:
+        self.resources_blocked = True
+        ws.close()
+
+    def _request_failed(self, request) -> None:
+        if request.url != ORIGIN + "/favicon.ico":
+            self.resources_blocked = True
+
+    def _route(self, route) -> None:
+        req = route.request
+        parsed = urlsplit(req.url)
+        if req.method == "GET" and (parsed.scheme, parsed.netloc) == ("https", "playtest-upload.invalid"):
+            file = self.files.get(unquote(parsed.path))
+            if file is not None:
+                media = "application/javascript" if file.suffix.lower() in {".js", ".mjs"} else mimetypes.guess_type(file.name)[0]
+                route.fulfill(path=file, content_type=media or "application/octet-stream", headers={
+                    "Content-Security-Policy": self.csp,
+                    "X-Content-Type-Options": "nosniff",
+                })
+                return
+        if req.url != ORIGIN + "/favicon.ico":
+            self.resources_blocked = True
+        if len(self.misses) < 1024 and len(req.url) <= 4096:
+            self.misses.add(req.url)
+        route.abort()
+
+    def is_miss(self, url: str) -> bool:
+        return url in self.misses or (self.resources_blocked and urlsplit(url).netloc != "playtest-upload.invalid")
+
+
+def _isolated_trial(root: Path, entry: Path) -> dict:
+    from .agent import POLICIES, run_episode
+    from .env import shutdown_browser
+
+    path = entry.resolve().relative_to(root.resolve())
+    url = ORIGIN + "/" + quote(path.as_posix())
+    site = UploadSite(root)
+    try:
+        result = run_episode(url, 20261105, POLICIES["curiosity"](seed=20261105),
+                             max_steps=20, offline=site, sandboxed=True)
+        report = {name: getattr(result, name) for name in (
+            "steps", "distinct_states", "reached_over", "reached_win", "render_note",
+        )}
+        report["action_trace"] = list(result.action_trace)
+        report["error"] = bool(result.error)
+        report["resources_blocked"] = site.resources_blocked
+        report["defect"] = None
+        if result.defect and not site.resources_blocked:
+            detail = result.defect.get("detail", {})
+            report["defect"] = {"kind": result.defect["kind"],
+                                "detail": {"note": str(detail.get("note", ""))[:400]}}
+        return report
+    finally:
+        shutdown_browser()
+        _reap_children()
+
+
+def run_upload_trial(root: Path, entry: Path) -> SimpleNamespace:
+    try:
+        result = _run_worker(["trial", str(root), str(entry)], 60)
+    except (subprocess.TimeoutExpired, OSError):
+        return SimpleNamespace(error=True)
+    if result.returncode != 0:
+        return SimpleNamespace(error=True)
+    try:
+        return SimpleNamespace(**json.loads(result.stdout))
+    except (ValueError, TypeError):
+        return SimpleNamespace(error=True)
+
+
+if __name__ == "__main__":
+    try:
+        if sys.argv[1] == "fetch":
+            sys.stdout.buffer.write(_direct_response(sys.stdin.buffer.read().decode("utf-8")))
+        elif sys.argv[1] == "unpack":
+            _unpack_zip(Path(sys.argv[2]), Path(sys.argv[3]))
+        elif sys.argv[1] == "trial":
+            _set_subreaper()
+            _deny_network()
+            sys.stdout.buffer.write(json.dumps(_isolated_trial(Path(sys.argv[2]), Path(sys.argv[3]))).encode("utf-8"))
+        else:
+            raise SystemExit(2)
+    except UploadError as exc:
+        sys.stdout.buffer.write(str(exc).encode("utf-8"))
+        raise SystemExit(3) from None

--- untracked file: playtest/evidence.py ---
diff --git a/playtest/evidence.py b/playtest/evidence.py
new file mode 100644
index 0000000..37c200f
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

--- untracked file: tests/m12_fix_benchmark.py ---
diff --git a/tests/m12_fix_benchmark.py b/tests/m12_fix_benchmark.py
new file mode 100644
index 0000000..fc4f92e
--- /dev/null
+++ b/tests/m12_fix_benchmark.py
@@ -0,0 +1,500 @@
+"""M12 固定批次修复评测：纯逻辑、fake 边界与安全负控，不启动浏览器或联网。"""
+from __future__ import annotations
+
+import hashlib
+import io
+import json
+import pathlib
+import sys
+import tempfile
+import unittest
+from contextlib import contextmanager, redirect_stdout
+from dataclasses import FrozenInstanceError, asdict
+from types import SimpleNamespace
+from unittest.mock import patch
+from urllib.error import HTTPError, URLError
+
+sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
+
+from benchmark import fixes
+from playtest.fixer import FixResult, LLMProposer, apply_patch, fix
+from playtest.llm import CallStat
+
+EXPECTED_SUITE = [
+    {"sample_id": "blocky-unwinnable", "game": "blocky-jump", "query": "?maxgap=6",
+     "seed": 20261105, "expected_kind": "unwinnable", "policy": "oracle"},
+    {"sample_id": "maze-softlock", "game": "maze-exit", "query": "?plant=keywall",
+     "seed": 20261105, "expected_kind": "softlock", "policy": "oracle"},
+    {"sample_id": "clicker-deadend", "game": "clicker-quest", "query": "?plant=deadend",
+     "seed": 20261105, "expected_kind": "ui_dead_end", "policy": "sweep"},
+]
+EXPECTED_SUITE_SHA256 = "edb211f15b98c29098d454c0b1d61ee8d01453f75c704b71e496f35b5e5c0567"
+OUTCOMES = (
+    "success", "defect_remains", "regression_defect", "regression_error",
+    "no_patch", "invalid_patch", "model_error", "unexpected_error",
+)
+SECRET_BODY = "SYNTHETIC_PRIVATE_ERROR_BODY"
+
+
+def result(*, ok: bool = False, patch_data: dict | None = None,
+           after: dict | None = None, regression: dict | None = None,
+           notes: list[str] | None = None) -> FixResult:
+    return FixResult(
+        ok=ok, proposer="llm", patch=patch_data or {},
+        defect_before={"kind": "unwinnable"}, defect_after=after,
+        regression=regression or {}, notes=notes or [],
+    )
+
+
+def baseline(sample: fixes.FixSample) -> dict:
+    return {
+        **asdict(sample), "error": None, "defect_kind": sample.expected_kind,
+        "pack": {"defect": {"kind": sample.expected_kind},
+                 "initial_state": {"seed": sample.seed}},
+    }
+
+
+class FakeConfig:
+    def __init__(self, available: bool = True) -> None:
+        self._available = available
+        self.model = "fake-model"
+        self.temperature = 0.2
+        self.max_tokens = 400
+        self.timeout_s = 90.0
+
+    def available(self) -> bool:
+        return self._available
+
+
+class FakeClient:
+    instances: list["FakeClient"] = []
+
+    def __init__(self) -> None:
+        self.cfg = FakeConfig()
+        self.stat = CallStat(calls=10, total_ms=1000)
+        self.complete_calls = 0
+        self.instances.append(self)
+
+    def complete(self, *args, **kwargs):
+        self.complete_calls += 1
+        raise AssertionError("pure tests must not call a model endpoint")
+
+
+class FakeProposer:
+    def __init__(self, client: FakeClient) -> None:
+        self.client = client
+        self.name = "llm"
+
+
+@contextmanager
+def batch_paths():
+    with tempfile.TemporaryDirectory(prefix="task-6-m12-") as tmp:
+        root = pathlib.Path(tmp)
+        with patch.multiple(
+            fixes, ROOT=root,
+            REPORT_PATH=root / "out" / "fix-benchmark.json",
+            PACK_DIR=root / "out" / "fix-benchmark" / "packs",
+        ):
+            yield root
+
+
+def fake_episode(url: str, seed: int, policy, max_steps: int) -> SimpleNamespace:
+    sample = next(s for s in fixes.SUITE if fixes.url_for(s.game, s.query) == url)
+    return SimpleNamespace(
+        error=None, defect={"kind": sample.expected_kind},
+        pack={"defect": {"kind": sample.expected_kind},
+              "initial_state": {"seed": seed}},
+    )
+
+
+def successful_fix(game_dir, pack, proposer, workdir, regression_seeds=None):
+    stat = proposer.client.stat
+    stat.calls += 2
+    stat.failures += 0
+    stat.total_prompt_tokens += 30
+    stat.total_completion_tokens += 10
+    stat.total_ms += 450
+    return result(
+        ok=True,
+        patch_data={"path": "index.html", "old": "a", "new": "b", "explanation": "fake"},
+        regression={"seeds": len(regression_seeds or []), "defects": {}, "errors": 0},
+    )
+
+
+class ClassificationTests(unittest.TestCase):
+    def test_all_fix_result_branches_are_classified(self) -> None:
+        cases = [
+            (result(ok=True, after={"kind": "unwinnable"}), "success"),
+            (result(after={"kind": "unwinnable"}), "defect_remains"),
+            (result(regression={"defects": {"crash": 1}}), "regression_defect"),
+            (result(regression={"errors": 1}), "regression_error"),
+            (result(), "no_patch"),
+            (result(patch_data={"path": "index.html", "old": "a", "new": "b"}),
+             "unexpected_error"),
+        ]
+        for value, expected in cases:
+            with self.subTest(expected=expected):
+                self.assertEqual(fixes.classify_outcome(value), expected)
+
+    def test_denominator_includes_every_outcome_once(self) -> None:
+        summary = fixes.summarize([
+            {"outcome": "success"}, {"outcome": "no_patch"}, {"outcome": "invalid_patch"},
+        ])
+        self.assertEqual(summary["single_attempt_success_rate"], 1 / 3)
+        self.assertEqual(summary["total"], 3)
+        self.assertEqual(sum(summary["outcome_counts"].values()), 3)
+        self.assertEqual(summary["attempts_per_sample"], 1)
+        self.assertNotIn("average_rounds", summary)
+
+    def test_outcome_counts_always_include_eight_categories(self) -> None:
+        summary = fixes.summarize([{"outcome": "success"}])
+        self.assertEqual(tuple(summary["outcome_counts"]), OUTCOMES)
+        self.assertEqual(summary["outcome_counts"]["success"], 1)
+        self.assertEqual(summary["outcome_counts"]["model_error"], 0)
+
+    def test_empty_batch_has_no_success_rate(self) -> None:
+        summary = fixes.summarize([])
+        self.assertIsNone(summary["single_attempt_success_rate"])
+        self.assertEqual(summary["total"], 0)
+        self.assertEqual(sum(summary["outcome_counts"].values()), 0)
+        self.assertEqual(summary["attempts_per_sample"], 1)
+        self.assertNotIn("average_rounds", summary)
+
+    def test_cost_delta_and_average_use_delta_calls(self) -> None:
+        before = CallStat(calls=10, failures=3, total_ms=1000,
+                          total_prompt_tokens=100, total_completion_tokens=40)
+        after = CallStat(calls=13, failures=5, total_ms=1450,
+                         total_prompt_tokens=130, total_completion_tokens=50)
+        before_snapshot = {**before.as_dict(), "total_ms": before.total_ms}
+        after_snapshot = {**after.as_dict(), "total_ms": after.total_ms}
+        delta = fixes.stat_delta(before_snapshot, after_snapshot)
+        self.assertEqual(delta, {
+            "calls": 3, "failures": 2, "prompt_tokens": 30,
+            "completion_tokens": 10, "total_ms": 450,
+        })
+        summary = fixes.summarize([
+            {"outcome": "success", "cost": delta},
+            {"outcome": "no_patch", "cost": {**delta, "calls": 0}},
+            {"outcome": "invalid_patch", "cost": {**delta, "calls": 6}},
+        ])
+        self.assertEqual(summary["average_calls_per_sample"], 3)
+        self.assertEqual(summary["average_prompt_tokens_per_sample"], 30)
+        self.assertEqual(summary["average_completion_tokens_per_sample"], 10)
+        self.assertEqual(summary["average_total_ms_per_sample"], 450)
+
+
+class SuiteAndPreflightTests(unittest.TestCase):
+    def test_suite_is_frozen_ordered_and_hash_pinned(self) -> None:
+        self.assertIsInstance(fixes.SUITE, tuple)
+        self.assertEqual([asdict(s) for s in fixes.SUITE], EXPECTED_SUITE)
+        self.assertEqual(fixes.suite_sha256(), EXPECTED_SUITE_SHA256)
+        with self.assertRaises(FrozenInstanceError):
+            fixes.SUITE[0].seed = 1
+
+    def test_valid_baselines_pass_preflight(self) -> None:
+        self.assertEqual(fixes.preflight([baseline(s) for s in fixes.SUITE]), [])
+
+    def test_preflight_rejects_each_required_mismatch(self) -> None:
+        mutations = [
+            ("sample_id", "unknown"), ("error", "browser failed"),
+            ("defect_kind", "crash"), ("pack", None), ("policy", "random"),
+            ("seed", 20261106), ("query", "?plant=none"), ("expected_kind", "crash"),
+        ]
+        for field, value in mutations:
+            rows = [baseline(s) for s in fixes.SUITE]
+            rows[1][field] = value
+            with self.subTest(field=field):
+                problems = fixes.preflight(rows)
+                self.assertTrue(problems)
+                self.assertIn("maze-softlock", " ".join(problems))
+
+    def test_preflight_rejects_duplicate_and_missing_samples(self) -> None:
+        rows = [baseline(s) for s in fixes.SUITE]
+        rows[1]["sample_id"] = rows[0]["sample_id"]
+        problems = fixes.preflight(rows)
+        self.assertTrue(any("duplicate" in p.lower() for p in problems))
+        self.assertTrue(any("maze-softlock" in p and "missing" in p.lower() for p in problems))
+
+    def test_one_bad_baseline_prevents_every_proposer_call(self) -> None:
+        FakeClient.instances.clear()
+        proposer_calls = []
+
+        def proposer_factory(client):
+            proposer_calls.append(client)
+            return FakeProposer(client)
+
+        def bad_episode(url, seed, policy, max_steps):
+            episode = fake_episode(url, seed, policy, max_steps)
+            if "maze-exit" in url:
+                episode.defect = {"kind": "unwinnable"}
+            return episode
+
+        with batch_paths() as root, patch.object(fixes, "run_episode", bad_episode):
+            rc, report = fixes.run_batch(FakeClient, proposer_factory)
+        self.assertEqual(rc, 2)
+        self.assertEqual(report["status"], "not_run")
+        self.assertEqual(report["not_run_reason"], "baseline_preflight_failed")
+        self.assertTrue(report["preflight"])
+        self.assertEqual(proposer_calls, [])
+        self.assertNotIn("single_attempt_success_rate", report["summary"])
+        self.assertFalse((root / "out" / "fix-benchmark" / "packs").exists())
+
+
+class BatchTests(unittest.TestCase):
+    def setUp(self) -> None:
+        FakeClient.instances.clear()
+
+    def test_unavailable_model_writes_not_run_without_browser_or_calls(self) -> None:
+        def unavailable_client():
+            client = FakeClient()
+            client.cfg = FakeConfig(available=False)
+            client.stat = CallStat()
+            return client
+
+        with batch_paths() as root, \
+                patch.object(fixes, "run_episode", side_effect=AssertionError("browser started")), \
+                redirect_stdout(io.StringIO()):
+            rc, report = fixes.run_batch(unavailable_client, FakeProposer)
+            report_exists = (root / "out" / "fix-benchmark.json").is_file()
+        self.assertEqual(rc, 2)
+        self.assertEqual(report["status"], "not_run")
+        self.assertEqual(report["not_run_reason"], "model_config_unavailable")
+        self.assertNotIn("single_attempt_success_rate", report["summary"])
+        self.assertEqual(report["samples"], [])
+        self.assertEqual(FakeClient.instances[0].complete_calls, 0)
+        self.assertEqual(FakeClient.instances[0].stat.calls, 0)
+        self.assertTrue(report_exists)
+
+    def test_empty_suite_is_not_run_not_zero_percent(self) -> None:
+        with batch_paths(), patch.object(fixes, "SUITE", ()), \
+                patch.object(fixes, "run_episode", side_effect=AssertionError("browser started")), \
+                redirect_stdout(io.StringIO()):
+            rc, report = fixes.run_batch(FakeClient, FakeProposer)
+        self.assertEqual(rc, 2)
+        self.assertEqual(report["status"], "not_run")
+        self.assertEqual(report["not_run_reason"], "empty_suite")
+        self.assertNotIn("single_attempt_success_rate", report["summary"])
+
+    def test_completed_batch_uses_fresh_clients_delta_cost_and_pack_hashes(self) -> None:
+        events = []
+        fix_calls = []
+
+        def episode(url, seed, policy, max_steps):
+            events.append(("baseline", pathlib.Path(url.split("?")[0]).parent.name))
+            self.assertEqual(max_steps, 120)
+            self.assertEqual(policy.name, next(s.policy for s in fixes.SUITE
+                                               if fixes.url_for(s.game, s.query) == url))
+            return fake_episode(url, seed, policy, max_steps)
+
+        def fix_spy(game_dir, pack, proposer, workdir, regression_seeds=None):
+            events.append(("fix", game_dir.name))
+            fix_calls.append((proposer.client, list(regression_seeds or [])))
+            return successful_fix(game_dir, pack, proposer, workdir, regression_seeds)
+
+        stdout = io.StringIO()
+        with batch_paths() as root, patch.object(fixes, "run_episode", episode), \
+                patch.object(fixes, "fix", fix_spy), redirect_stdout(stdout):
+            rc, report = fixes.run_batch(FakeClient, FakeProposer)
+            pack_bytes = {
+                row["sample_id"]: (root / row["baseline"]["pack_path"]).read_bytes()
+                for row in report["samples"]
+            }
+            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
+        self.assertEqual(rc, 0)
+        self.assertEqual(report["schema"], "playtest-fix-benchmark/1")
+        self.assertEqual(report["status"], "completed")
+        self.assertEqual(report["suite_sha256"], EXPECTED_SUITE_SHA256)
+        self.assertEqual(report["prompt_version"], "fix-proposer/1")
+        self.assertEqual(report["model"], "fake-model")
+        self.assertEqual(report["temperature"], 0.2)
+        self.assertEqual(report["max_tokens"], 400)
+        self.assertEqual(report["timeout_s"], 90.0)
+        self.assertEqual(report["preflight"], [])
+        self.assertEqual([e[0] for e in events], ["baseline"] * 3 + ["fix"] * 3)
+        self.assertEqual(len({id(client) for client, _ in fix_calls}), 3)
+        self.assertIs(fix_calls[0][0], FakeClient.instances[0])
+        self.assertEqual(len(FakeClient.instances), 3)
+        for sample, row, (_, seeds) in zip(fixes.SUITE, report["samples"], fix_calls):
+            self.assertEqual(row["sample_id"], sample.sample_id)
+            self.assertEqual(row["seed"], sample.seed)
+            self.assertEqual(seeds, [sample.seed + i for i in range(1, 6)])
+            self.assertEqual(row["regression_seeds"], seeds)
+            self.assertEqual(row["outcome"], "success")
+            self.assertEqual(row["cost"], {
+                "calls": 2, "failures": 0, "prompt_tokens": 30,
+                "completion_tokens": 10, "total_ms": 450,
+            })
+            self.assertIsNone(row["error"])
+            self.assertTrue(row["result"]["ok"])
+            rel = f"out/fix-benchmark/packs/{sample.sample_id}.json"
+            self.assertEqual(row["baseline"]["pack_path"], rel)
+            self.assertEqual(row["baseline"]["pack_sha256"], hashlib.sha256(pack_bytes[sample.sample_id]).hexdigest())
+        self.assertEqual(report["summary"]["single_attempt_success_rate"], 1.0)
+        self.assertEqual(report["summary"]["average_calls_per_sample"], 2)
+        self.assertIn("3/3", stdout.getvalue())
+        self.assertNotIn("last_error", serialized)
+        self.assertNotIn("avg_ms", serialized)
+        self.assertNotIn("api_key", serialized)
+        self.assertNotIn("base_url", serialized)
+
+    def test_sample_exceptions_do_not_interrupt_batch_and_hide_messages(self) -> None:
+        calls = []
+
+        def fix_spy(game_dir, pack, proposer, workdir, regression_seeds=None):
+            calls.append(game_dir.name)
+            if game_dir.name == "blocky-jump":
+                raise ValueError(SECRET_BODY)
+            if game_dir.name == "maze-exit":
+                return successful_fix(game_dir, pack, proposer, workdir, regression_seeds)
+            raise RuntimeError(SECRET_BODY)
+
+        with batch_paths() as root, patch.object(fixes, "run_episode", fake_episode), \
+                patch.object(fixes, "fix", fix_spy), redirect_stdout(io.StringIO()):
+            rc, report = fixes.run_batch(FakeClient, FakeProposer)
+            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
+        self.assertEqual(rc, 0)
+        self.assertEqual(calls, ["blocky-jump", "maze-exit", "clicker-quest"])
+        self.assertEqual([r["outcome"] for r in report["samples"]],
+                         ["invalid_patch", "success", "unexpected_error"])
+        self.assertEqual([r["error"] for r in report["samples"]],
+                         ["ValueError", None, "RuntimeError"])
+        self.assertIsNone(report["samples"][0]["result"])
+        self.assertEqual(report["summary"]["single_attempt_success_rate"], 1 / 3)
+        self.assertNotIn(SECRET_BODY, serialized)
+
+    def test_no_patch_with_client_failure_is_model_error_and_redacts_notes(self) -> None:
+        def failed_fix(game_dir, pack, proposer, workdir, regression_seeds=None):
+            stat = proposer.client.stat
+            stat.calls += 1
+            stat.failures += 1
+            stat.last_error = f"HTTPError 429: {SECRET_BODY}"
+            return result(notes=[stat.last_error])
+
+        with batch_paths() as root, patch.object(fixes, "run_episode", fake_episode), \
+                patch.object(fixes, "fix", failed_fix), redirect_stdout(io.StringIO()):
+            rc, report = fixes.run_batch(FakeClient, FakeProposer)
+            serialized = (root / "out" / "fix-benchmark.json").read_text(encoding="utf-8")
+        self.assertEqual(rc, 0)
+        self.assertEqual([r["outcome"] for r in report["samples"]], ["model_error"] * 3)
+        self.assertEqual([r["error"] for r in report["samples"]], ["HTTP 429"] * 3)
+        self.assertEqual(report["samples"][0]["result"]["notes"], ["HTTP 429"])
+        self.assertNotIn(SECRET_BODY, serialized)
+        self.assertNotIn("last_error", serialized)
+
+    def test_runtime_exception_with_http_failure_is_model_error(self) -> None:
+        def failed_fix(game_dir, pack, proposer, workdir, regression_seeds=None):
+            proposer.client.stat.failures += 1
+            proposer.client.stat.last_error = f"HTTPError 503: {SECRET_BODY}"
+            raise RuntimeError(SECRET_BODY)
+
+        with batch_paths(), patch.object(fixes, "run_episode", fake_episode), \
+                patch.object(fixes, "fix", failed_fix), redirect_stdout(io.StringIO()):
+            rc, report = fixes.run_batch(FakeClient, FakeProposer)
+        self.assertEqual(rc, 0)
+        self.assertEqual([r["outcome"] for r in report["samples"]], ["model_error"] * 3)
+        self.assertEqual([r["error"] for r in report["samples"]], ["HTTP 503"] * 3)
+
+
+class SafetyTests(unittest.TestCase):
+    def test_apply_patch_accepts_allowed_nested_source(self) -> None:
+        with tempfile.TemporaryDirectory() as td:
+            staged = pathlib.Path(td) / "staged"
+            target = staged / "js" / "nested" / "game.js"
+            target.parent.mkdir(parents=True)
+            target.write_bytes(b"before")
+            apply_patch(staged, {"path": "js/nested/game.js", "old": "before", "new": "after"},
+                        {"js/nested/game.js"})
+            self.assertEqual(target.read_bytes(), b"after")
+
+    def test_apply_patch_rejects_untrusted_paths_without_external_writes(self) -> None:
+        cases = [
+            ("traversal", "../../outside.txt"),
+            ("absolute", None),
+            ("backslash", r"..\..\outside.txt"),
+            ("windows_drive", r"C:\outside.txt"),
+            ("empty_segment", "js//game.js"),
+            ("dot_segment", "js/./game.js"),
+            ("not_allowed", "other.js"),
+            ("empty", ""),
+            ("dot", "."),
+            ("parent", ".."),
+            ("nul", "js/game.js\0"),
+            ("non_string", 7),
+        ]
+        for label, untrusted in cases:
+            with self.subTest(path=label), tempfile.TemporaryDirectory() as td:
+                root = pathlib.Path(td)
+                staged = root / "staged"
+                allowed = staged / "js" / "game.js"
+                other = staged / "other.js"
+                allowed.parent.mkdir(parents=True)
+                allowed.write_bytes(b"allowed-before")
+                other.write_bytes(b"other-before")
+                outside = root / "outside.txt"
+                outside.write_bytes(b"OUTSIDE_BEFORE")
+                path = str(outside) if untrusted is None else untrusted
+                with self.assertRaises(ValueError):
+                    apply_patch(staged, {"path": path, "old": "BEFORE", "new": "AFTER"},
+                                {"js/game.js"})
+                self.assertEqual(outside.read_bytes(), b"OUTSIDE_BEFORE")
+                self.assertEqual(allowed.read_bytes(), b"allowed-before")
+                self.assertEqual(other.read_bytes(), b"other-before")
+
+    def test_fix_rejects_external_patch_before_browser_verification(self) -> None:
+        with tempfile.TemporaryDirectory() as td:
+            root = pathlib.Path(td)
+            game = root / "game"
+            game.mkdir()
+            original = game / "index.html"
+            original.write_bytes(b"GAME_BEFORE")
+            outside = root / "outside.txt"
+            outside.write_bytes(b"OUTSIDE_BEFORE")
+            proposer = SimpleNamespace(
+                name="fake", propose=lambda pack, sources: {
+                    "path": "../../outside.txt", "old": "OUTSIDE_BEFORE", "new": "OUTSIDE_AFTER",
+                },
+            )
+            pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
+            with patch("playtest.fixer.rerun_defect") as rerun, \
+                    patch("playtest.fixer.regression") as regression:
+                with self.assertRaises(ValueError):
+                    fix(game, pack, proposer, root / "work")
+            self.assertEqual(outside.read_bytes(), b"OUTSIDE_BEFORE")
+            self.assertEqual(original.read_bytes(), b"GAME_BEFORE")
+            rerun.assert_not_called()
+            regression.assert_not_called()
+
+    def test_fix_no_patch_redacts_client_error_in_notes_and_json(self) -> None:
+        for error, expected in (
+            (f"HTTPError 401: {SECRET_BODY}", "HTTP 401"),
+            (f"ConnectionError: {SECRET_BODY}", "LLMClient"),
+        ):
+            with self.subTest(error=error), tempfile.TemporaryDirectory() as td:
+                root = pathlib.Path(td)
+                game = root / "game"
+                game.mkdir()
+                (game / "index.html").write_bytes(b"GAME_BEFORE")
+                proposer = SimpleNamespace(
+                    name="llm", propose=lambda pack, sources: None,
+                    client=SimpleNamespace(stat=CallStat(last_error=error)),
+                )
+                pack = {"defect": {"kind": "deadend"}, "initial_state": {"seed": 1}}
+                result = fix(game, pack, proposer, root / "work")
+                self.assertFalse(result.ok)
+                self.assertEqual(result.notes, ["llm 未给出补丁", expected])
+                self.assertNotIn(SECRET_BODY, json.dumps(result.to_json()))
+
+    def test_safe_error_never_returns_exception_text(self) -> None:
+        self.assertEqual(fixes.safe_error(ValueError(SECRET_BODY)), "ValueError")
+        self.assertEqual(fixes.safe_error(URLError(SECRET_BODY)), "URLError")
+        exc = HTTPError("https://secret.invalid", 401, SECRET_BODY, {}, None)
+        self.assertEqual(fixes.safe_error(exc), "HTTP 401")
+        self.assertNotIn(SECRET_BODY, fixes.safe_error(exc))
+
+    def test_prompt_version_is_exposed_without_changing_proposer_name(self) -> None:
+        self.assertEqual(LLMProposer.PROMPT_VERSION, "fix-proposer/1")
+        self.assertEqual(LLMProposer.name, "llm")
+
+
+if __name__ == "__main__":
+    unittest.main(verbosity=2)
