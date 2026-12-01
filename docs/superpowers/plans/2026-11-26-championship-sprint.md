# PlayTest Championship Sprint Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship an evidence-grounded HTML5 QA / Fix Agent with an accepted upload sandbox and a fixed-batch, single-attempt model repair evaluation.

**Architecture:** Keep the existing trace / replay / detector / fixer core. Accept the existing upload-safety candidate rather than rewriting it. Add a pure evidence validator between model output and report rendering. Add a separate live-model benchmark that reuses `fix()` and records every sample outcome and per-sample cost delta.

**Tech Stack:** Python >=3.10, Playwright / Chromium, Gradio, standard-library JSON / pathlib / hashlib / subprocess, Linux seccomp, Windows Job Object, standalone regression scripts.

**Spec:** `docs/superpowers/specs/2026-11-26-championship-sprint-design.md`

## Global Constraints

- Work in `D:\AI游戏比赛\repo-upload-safety` on `fix/upload-safety-1123`; do not rewrite git history.
- Do not modify `probe/`, detector thresholds, game fixtures, or replay semantics to make a gate green.
- Do not commit, push, deploy, publish, contact authors, or formally submit.
- Never read, print, log, or persist credential values. Check availability with booleans only.
- Every Python verification command sets `PYTHONUTF8=1` and uses `../.venv/Scripts/python.exe`.
- Every completion claim requires a fresh command, real exit code, and readable output.
- `fast` / `full` must not require model credentials; the live repair batch is a separate command.
- Source evidence uses 1-based inclusive line ranges and exact full-line excerpts.
- Behavior evidence uses 1-based inclusive action ranges and `unchanged` / `changed` relations.
- A model repair batch reports single-attempt success rate only; no average repair rounds.
- UI changes require current-tree browser use, golden-path and edge-case checks, screenshots, and mobile overflow inspection.

## File Map

| File | Responsibility |
|---|---|
| `playtest/upload.py` | Existing candidate: bounded staging, URL fetch, worker governance, network isolation, offline upload site |
| `playtest/env.py` | Existing candidate: sandbox-aware Chromium launch and browser resolution |
| `playtest/ui.py` | Existing candidate: registered-upload routing, isolated trial, download guard, replay ingestion |
| `playtest/agent.py` | Expose recorded `action_trace` without advancing the recording environment |
| `playtest/evidence.py` | Numbered source context and structured evidence validation |
| `playtest/analyze.py` | Send trace to model, validate suggestions, expose rejection counts, render verified evidence |
| `playtest/fixer.py` | Reuse existing single-attempt fix; add prompt version metadata only |
| `benchmark/fixes.py` | Fixed repair suite, preflight, per-sample outcomes, costs, summary, JSON report |
| `tests/m11_evidence.py` | Evidence validator and analyzer integration positive / negative controls |
| `tests/m12_fix_benchmark.py` | Repair benchmark classification and denominator tests without model calls |
| `tools/certify.py` | Run m11 / m12 in the production `fast` path |
| `tests/m10_analyze.py` | Upgrade old valid fixture to a real line reference; preserve upload-safety coverage |
| `README.md`, `docs/integrate-in-20-lines.md` | Document verified report evidence, sandbox boundary, and honest repair metric |
| `out/fix-benchmark.json` | Generated live or not-run report; gitignored, never hand-edited |

---

### Task 1: Accept the Upload-Safety Candidate

**Files:**
- Review: `playtest/upload.py:41-580`, `playtest/env.py:53-230`, `playtest/ui.py:659-914`
- Review: `Dockerfile:1-40`, `tests/m10_analyze.py`, `tests/release_ui.py`
- Modify only if a reproduced defect requires it.

**Interfaces:**
- Consumes: existing `stage_upload`, `fetch_public_html`, `run_upload_trial`, `entry_point`, `UploadError`.
- Produces: accepted candidate diff and fresh Windows / target-Linux evidence; no API change.

- [ ] **Step 1: Confirm the candidate and baseline**

Run:

```bash
git status --short
git diff --check
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m10_analyze.py
```

Expected: candidate files match the design; `m10` ends with its PASS summary and RC=0. `git diff --check` may currently report CRLF-added lines in `ui.py`; treat that as a line-ending defect to fix, not as permission to ignore whitespace.

- [ ] **Step 2: Normalize only the affected file if the check is red**

Read the byte counts first:

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe -c "from pathlib import Path; p=Path('playtest/ui.py'); b=p.read_bytes(); print({'bytes':len(b),'crlf':b.count(bytes([13,10])),'lf':b.count(bytes([10])),'bare_cr':b.count(bytes([13]))})"
```

If the file is entirely CRLF, replace `b"\r\n"` with `b"\n"` and assert the result differs. If line endings are mixed, stop and inspect the mixed ranges before editing. Re-run `git diff --check`.

- [ ] **Step 3: Run the production fast gate**

Run:

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tools/certify.py fast
```

Expected: `certification fast: PASS rc=0`; every step has RC=0. A failure stops acceptance and is debugged by root cause.

- [ ] **Step 4: Independent security review**

Dispatch a read-only reviewer with the exact candidate diff and these questions: Can uploaded bytes reach an unsandboxed browser? Can a URL fetch reach a non-global address or follow a redirect? Can ZIP entries escape staging? Can a worker or browser descendant survive timeout? Can Gradio expose arbitrary files? Require file:line evidence and reproducible P0 / P1 only.

- [ ] **Step 5: Target-Linux verification**

Run the candidate in the prepared isolated Linux environment. Record image identity, command, real RC, and log hashes. Verify: non-root UID, seccomp IP-socket denial, AF_UNIX availability, Chromium sandbox launch, upload end-to-end, timeout cleanup, and no credential variables in the worker environment. If Docker / target Linux is unavailable, mark this leg blocked; do not substitute a Windows pass.

- [ ] **Step 6: Review the accepted diff**

Run:

```bash
git diff --stat
git status --short
```

Acceptance requires no unexplained file changes and no unresolved P0 / P1. Do not commit.

---

### Task 2: Expose the Recorded Action Trace

**Files:**
- Modify: `playtest/agent.py:41-58`, `playtest/agent.py:171-208`
- Test: `tests/m0_smoke.py:99-105`, `tests/m11_evidence.py`

**Interfaces:**
- Produces: `EpisodeResult.action_trace: list[dict[str, Any]]`.
- Each item is the existing recorder row: `i`, `action`, `frame`, `hash_before`, `hash_after`, `over`, `win`, `errors`, `violations`.
- `action_trace` never triggers an extra `env.step`, `env.read`, `_advance`, or detector probe.

- [ ] **Step 1: Add the failing trace assertion**

In `tests/m0_smoke.py`, immediately after the existing baseline defect assertion, add:

```python
if res.pack:
    check("EpisodeResult 暴露原始动作轨迹",
          res.action_trace == res.pack["actions"],
          f"trace={len(res.action_trace)} pack={len(res.pack['actions'])}")
```

Run:

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m0_smoke.py
```

Expected: FAIL because `EpisodeResult` has no `action_trace`.

- [ ] **Step 2: Add the field without changing behavior**

```python
action_trace: list[dict[str, Any]] = field(default_factory=list)
```

Import `field` from `dataclasses`. On every normal `EpisodeResult` return after recording, assign `action_trace=list(recorder.actions)`. The exception return keeps the empty default.

- [ ] **Step 3: Verify the existing determinism and safety assertions**

Run:

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m0_smoke.py
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m2_fix.py
```

Expected: both RC=0; recorded action sequences remain identical across repeated runs; fix behavior is unchanged.

---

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

### Task 4: Ground Analyzer Suggestions and Render Verified Evidence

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

### Task 5: Wire Evidence Tests into Certification

**Files:**
- Modify: `tools/certify.py:29-41`
- Modify: `tests/m4_certify.py:42-59`

**Interfaces:**
- `steps_for(root, "fast", python)` includes `tests/m11_evidence.py` and `tests/m12_fix_benchmark.py` after Task 6 creates m12.
- `full` and `release` inherit the fast list.

- [ ] **Step 1: Add a failing certification wiring assertion**

In `tests/m4_certify.py`, add:

```python
names = [step.name for step in certify.steps_for(root, "fast", sys.executable)]
check("fast 认证覆盖 evidence 与修复评测测试",
      "tests/m11_evidence.py" in names and "tests/m12_fix_benchmark.py" in names,
      str(names))
```

Run the test and verify it fails before editing the certifier.

- [ ] **Step 2: Add both files to FAST_FILES**

Insert the exact relative paths into `FAST_FILES`. Do not add the live model benchmark command to `fast`, `full`, or `release`.

- [ ] **Step 3: Verify the certifier and fast path**

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m4_certify.py
PYTHONUTF8=1 ../.venv/Scripts/python.exe tools/certify.py fast
```

Expected: both RC=0 and `evidence/latest.json` lists both new tests with RC=0.

---

### Task 6: Implement Fixed-Batch Repair Evaluation

**Files:**
- Create: `benchmark/fixes.py`
- Create: `tests/m12_fix_benchmark.py`
- Modify: `playtest/fixer.py:55-109`

**Interfaces:**
- `SUITE: tuple[FixSample, ...]` with the three fixed samples from the spec.
- `classify_outcome(result: FixResult) -> str`
- `safe_error(exc: BaseException) -> str`
- `stat_delta(before: dict, after: dict) -> dict`
- `summarize(rows: list[dict]) -> dict`
- `preflight(samples: list[dict]) -> list[str]`
- `run_batch(client_factory=LLMClient, proposer_factory=LLMProposer) -> tuple[int, dict]`
- `main(argv: list[str] | None = None) -> int`
- Output: `out/fix-benchmark.json`, schema `playtest-fix-benchmark/1`.

- [ ] **Step 1: Write classification and denominator tests**

Create fake `FixResult` objects for all outcomes. Assert:

```python
assert summarize([
    {"outcome": "success"}, {"outcome": "no_patch"}, {"outcome": "invalid_patch"},
])["single_attempt_success_rate"] == 1 / 3
```

Assert `total == sum(outcome_counts.values())`, `attempts_per_sample == 1`, no `average_rounds` key, and an empty batch returns RC=2 / no rate rather than 0%.

- [ ] **Step 2: Write cost and preflight tests**

Assert `stat_delta` subtracts calls, failures, prompt tokens, completion tokens, and total milliseconds; recomputed average uses delta calls, not cumulative calls. Assert one bad preflight sample prevents every proposer call. Assert unavailable model config returns RC=2 and `status == "not_run"`.

- [ ] **Step 3: Run and verify RED**

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m12_fix_benchmark.py
```

Expected: import failure because `benchmark.fixes` does not exist.

- [ ] **Step 4: Add prompt version metadata**

In `LLMProposer`, add:

```python
PROMPT_VERSION = "fix-proposer/1"
```

Do not change patch generation behavior in this task.

- [ ] **Step 5: Implement preflight and sample execution**

Preflight uses `CONTROL_BY_KIND` semantics: `oracle` for unwinnable / softlock, `sweep` for ui_dead_end. Require `episode.error is None`, expected defect kind, and a pack. Save each baseline pack under `out/fix-benchmark/packs/` using existing `save_pack`.

For each sample, use a fresh client. Record before / after `CallStat.as_dict()`. Call `fix()` with `regression_seeds=[seed + i for i in range(1, 6)]`. Catch `ValueError / FileNotFoundError` from patch application as `invalid_patch`; catch model / runtime exceptions as `model_error / unexpected_error` while retaining the sample row.

- [ ] **Step 6: Implement outcome classification**

Use the existing three-leg result:

```python
if result.ok:
    return "success"
if result.defect_after:
    return "defect_remains"
if result.regression.get("defects"):
    return "regression_defect"
if result.regression.get("errors"):
    return "regression_error"
return "no_patch" if not result.patch else "unexpected_error"
```

A model client failure with no patch is `model_error` when `failures` increased or `last_error` is non-empty; otherwise `no_patch`.

- [ ] **Step 7: Write a complete report and safe summary**

Report fields: `schema`, `status`, `started_at`, `finished_at`, `suite_sha256`, `model`, `temperature`, `max_tokens`, `timeout_s`, `prompt_version`, `preflight`, `samples`, `summary`, `not_run_reason` when applicable. Never store `api_key` or raw endpoint error bodies. `safe_error` returns an exception class or `HTTP <status>` only.

Print every sample outcome and the final rate as `success/total`; do not print a percentage alone. Return RC=0 when the batch ran to completion, regardless of individual repair failures; RC=2 means the batch did not run.

- [ ] **Step 8: Verify pure logic and fixture preflight**

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m12_fix_benchmark.py
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m2_fix.py
```

Expected: both RC=0. Then run the real command only after checking model availability as a boolean. If unavailable, require `status=not_run`, RC=2, and zero model calls.

---

### Task 7: Documentation, Browser Acceptance, and Final Audit

**Files:**
- Modify: `README.md:36-61`, `README.md:120-160`, `README.md:207-265`, `README.md:325-344`
- Modify: `docs/integrate-in-20-lines.md`
- Modify only after implementation: `D:\AI游戏比赛\提交物料\提交清单.md`, `D:\AI游戏比赛\raw\工时台账.md`
- Generated: `out/fix-benchmark.json`, `evidence/latest.json`, screenshots under `out/`.

**Interfaces:**
- Consumes: accepted code and fresh test / benchmark evidence.
- Produces: user-facing claims that match the implementation and current measurements.

- [ ] **Step 1: Update product wording**

Describe PlayTest as an evidence-grounded HTML5 QA / Fix Agent. Document exact source and behavior evidence shapes, rejection disclosure, Linux public-upload boundary, and the fixed three-sample single-attempt repair metric. Remove any implication that all third-party replay is bit-identical or that model playtesting beats the clue baseline.

- [ ] **Step 2: Run current-tree UI acceptance**

Start the current candidate UI on an unused loopback port. Use a real browser to: analyze bundled 2048; upload tiny clicker; verify accepted evidence is visible; exercise a malformed / unverifiable report fixture through the pure integration test; verify replay download and invalid-pack rejection; check 390px layout for horizontal overflow; capture screenshots. Do not claim visual acceptance from unit tests alone.

- [ ] **Step 3: Run full verification**

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tools/certify.py full
```

Expected: `certification full: PASS rc=0`. Preserve the separate strict canonical 12/14 RC=1 fact; this full pass does not erase it.

- [ ] **Step 4: Independent diff review**

Review security, evidence, and benchmark changes separately. Require reproducible file:line findings. Fix all P0 / P1 before the final run; record rejected review suggestions with reasons.

- [ ] **Step 5: Update external materials and hand off**

Update the submission checklist and labor ledger with actual commands, RCs, report paths, model-batch status, Linux status, and remaining user actions. Do not fabricate video, public links, submission receipt, Spark hardware results, or administrator cleanup.

- [ ] **Step 6: Final source-bound check**

Run `git status --short`, `git diff --check`, and a fresh `tools/certify.py full`. Compare `evidence/latest.json.source.sha256` and `sha256_after`; require equality and RC=0. The final response lists changed files, evidence paths, exact RCs, and unresolved external actions. Do not commit or deploy.
