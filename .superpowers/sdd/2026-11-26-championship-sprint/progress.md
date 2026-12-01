# SDD ledger — plan: docs/superpowers/plans/2026-11-26-championship-sprint.md

## Workspace and constraints
- Worktree: `D:\AI游戏比赛\repo-upload-safety`, branch `fix/upload-safety-1123`.
- Detection: `GIT_DIR=/d/AI游戏比赛/repo/.git/worktrees/repo-upload-safety`; `GIT_COMMON=/d/AI游戏比赛/repo/.git`; superproject check returned empty, so this is a linked worktree, not a submodule.
- Existing candidate changes are user work and must be preserved.
- Python: `../.venv/Scripts/python.exe`; no dependency installation.
- No commit, push, deploy, publish, formal submission, author contact, or credential reads.
- Agent tool exposes no model selector. All subagents inherit the available session model; no model ID or tier is guessed.

## Pre-flight conflict scan
| Tasks / interfaces | Produced vs consumed | Finding and ruling |
|---|---|---|
| 1 → 2, 3, 4 | Accepted upload candidate vs later analyzer/trace changes | Shared `env.py` / `analyze.py` surfaces. Keep Task 1 scoped to reproduced upload defects; do not pre-implement evidence work. |
| 1 → 7 | `ui.py`, `tests/release_ui.py` vs browser acceptance | Task 7 consumes accepted UI. Preserve Task 1 fixes and re-test browser after later changes. |
| 2 → 3, 4 | `EpisodeResult.action_trace` vs validator/analyzer | Consistent. Task 2 changes only `agent.py` and `m0`; the plan's mention of `m11` is satisfied when Task 3 creates it. |
| 3 → 4 | `validate_evidence`, `source_files`, `numbered_sources` vs analyzer integration | Consistent; analyzer keeps `_read_sources` compatibility while switching to numbered context. |
| 3 → 5 | `tests/m11_evidence.py` vs FAST_FILES | Consistent only after Task 3 creates the file. |
| 4 → 5 | Analyzer integration tests vs FAST_FILES | Consistent; fast must execute the integrated tests, not only the pure validator tests. |
| 5 ↔ 6 | FAST_FILES names `tests/m12_fix_benchmark.py` before Task 6 creates it | **Conflict:** textual order is impossible. Ruling: execute Task 6 before Task 5, then wire both m11 and m12 into fast. Cost if wrong: one extra ordering edit; no API impact. |
| 5 → 7 | fast coverage vs full/release final gate | Consistent; full and release inherit fast, so no duplicate list is allowed. |
| 6 → 7 | `out/fix-benchmark.json` vs public claims | Consistent; absent/unavailable model yields `not_run` and no success rate. |
| All → 7 | All implementation and test evidence vs final docs/audit | Consistent; no claim may precede its fresh RC/log evidence. |
| Task 1 self | baseline / normalize / fast / review / Linux / diff | Self-consistent. Current `ui.py` is wholly CRLF (914 CRLF, 914 LF, 0 bare CR), so whole-file LF normalization is permitted. Linux leg may reuse only same-byte prior evidence; otherwise remains explicitly blocked. |
| Task 2 self | missing-field RED vs field assignment | Self-consistent. Every normal recorded return must expose the trace; exception return keeps the default. |
| Task 3 self | exact tests vs validator behavior | Self-consistent. Source path membership and behavior continuity are independent of subjective suggestion quality. |
| Task 4 self | structured fixture vs old `code_ref` parser | Self-consistent. `code_ref` becomes derived display text, not a model-supplied trust anchor. |
| Task 5 self | wiring assertion vs FAST_FILES | Text references Task 6 output; execution ruling above resolves it. Live model batch stays outside certification. |
| Task 6 self | required `classify_outcome(result)` vs model-error cost evidence | **Ambiguity:** cost delta is not part of `FixResult`. Ruling: keep `classify_outcome(result)` for returned results; the sample runner may reclassify a no-patch row as `model_error` from that sample's stat delta. Exceptions are classified in the runner. |
| Task 7 self | docs / browser / full / review / final digest | Self-consistent. Strict canonical 12/14 remains a separate red fact. External actions stay user-owned. |

## Rulings
- Ruling: SDD will use uncommitted diff snapshots rather than creating review commits — user explicitly prohibited commits — review packages will bind tree state and file digests. Cost if wrong: no commit-local recovery map, mitigated by per-task reports and snapshots in this ignored workspace.
- Ruling: Task 6 executes before Task 5 because Task 5 consumes the file Task 6 creates — plan text is internally ordered against itself. Cost if wrong: task numbering differs from execution order, recorded here.
- Ruling: Task 1's target-Linux leg is blocked if Docker/target Linux is unavailable; prior same-byte Linux evidence may be cited only after byte comparison — a Windows pass cannot substitute. Cost if wrong: candidate acceptance remains partial and public deployment claims stay prohibited.
- Ruling: current session model is inherited for all subagents because the Agent schema has no selector — Qoder integration forbids inventing model parameters. Cost if wrong: no tier-based cost optimization, but no capability misrepresentation.

## Execution log

### Task 1: complete
- Implementer: `task-1-upload-acceptance`; report: `task-1-report.md`; status `DONE_WITH_CONCERNS`.
- Reviewer: `task-1-security-reviewer`; report: `task-1-review.md`; SPEC_COMPLIANCE=PASS, CODE_QUALITY=APPROVED, P0/P1=0/0.
- Main-controller fix before dispatch: `playtest/ui.py` wholly CRLF → LF, 914 CRLF removed, reverse transform byte-equal. `git diff --check` RC=0.
- Fresh m10 RC=0: 38 PASS / 4 Linux-only NOT_RUN.
- Fresh fast RC=0: 12/12 steps, `evidence/latest.json` started `2026-11-25T18:44:51.784571+00:00`, source before/after `46a1677b178d48007789338c4872997ad24834daa59e3f72d822f5016e1d7c4b`.
- Review package: `task-1-review-package.md`, SHA-256 `ee83d635994515cbf3e522e46e66bc92b528457d601064f0ffdecda93667443d`.
- Linux remains `blocked/reuse_not_proven`: 8/9 original file bytes match historical accepted patch; `ui.py` differs only by CRLF→LF. Docker is uninstalled and must not be reinstalled. Historical default Docker seccomp Arm A failed; custom-profile Arm B passed. Worker credential enumeration was not measured.
- No production code changed by implementer/reviewer. No commit/push/deploy/publish. Task accepted for further implementation only, not Linux deployment acceptance.

### Task 2: complete
- Implementer: `task-2-action-trace`; report `task-2-report.md`; status DONE.
- Reviewer: `task-2-trace-reviewer`; report `task-2-review.md`; SPEC_COMPLIANCE=PASS, CODE_QUALITY=APPROVED, P0/P1=0/0.
- RED: m0 RC=1, baseline defect passed then `AttributeError: EpisodeResult has no action_trace`; log `task-2-red.log`.
- GREEN: m0 RC=0 (`trace=8 pack=8`, replay 8/8 bit_reproducible); m2 RC=0; logs `task-2-green-m0.log`, `task-2-green-m2.log`.
- Minimal production change: dataclass field at end, two normal returns copy `recorder.actions`, exception keeps independent empty default; no browser/probe calls added.
- Task-only review package reconstructed against HEAD + accepted Task 1 patch; SHA-256 `031a87be4bc9cd675bec2ac2b3105d258e71340a614471d02b6b21a95dd68510`.
- Current target hashes: `agent.py=60ae7c8c84d7b109c98bccb937443833512c3e764568eaeb837f10984a06f2f8`, `m0_smoke.py=f4cba8a46eec14d26bc2cd4d62a6512f67b3cb239415d0808bc3e85a071e915e`.

### Task 3: complete
- Implementer: `task-3-evidence-validator`; report `task-3-report.md`; initial status DONE_WITH_CONCERNS. The task tool was prematurely marked complete before controller/reviewer gates; controller restored it to in_progress and did not treat the implementer's PASS as acceptance.
- Initial reviewer: `task-3-evidence-reviewer`; report `task-3-review.md`; SPEC_COMPLIANCE=FAIL, P0/P1=0/1. P1-1: a partially displayed trailing blank line was present in prompt text but lost when context was reparsed with `splitlines()`.
- Fix implementer: `task-3-blank-line-fix`; report `task-3-fix-report.md`. TDD RED RC=1 at the new visible-blank-line assertion; minimal helper fix restores the displayed blank line without exposing hidden rows/files.
- Scoped re-reviewer: `task-3-scoped-rereviewer`; report `task-3-rereview.md`; SPEC_COMPLIANCE=PASS, CODE_QUALITY=APPROVED, P0/P1=0/0, P1-1=CLOSED. Independent 4221-budget probe passed; hidden rows/files remained rejected.
- Fresh controller m11 RC=0: 16/16 PASS; `git diff --check` RC=0. Reviewer fresh m10 RC=0: 38 PASS / 4 Linux-only NOT_RUN; existing Gradio warnings retained.
- Current hashes: `evidence.py=966fb6e64a7f04b698db654453039c35cf16cda4f87ed818d45639ec4d7d4d3d`, `m11_evidence.py=d73295f93aeada9733987b84fb7c1fa6c16c8fb59a7114617f709f3df9ea27df`, `analyze.py=f995c86b4c482532e81b79dc8cb09b97201bf9d597322fa21d9c86a6fb74971d`.
- Updated review package SHA-256 `2189ee250cab426d6d3307859112b690e88775a49f364846297eda25572e29d1`.
- 2048 remains 21969/22000 chars: storage partial 21/63 lines; `js/tile.js` not shown and not verifiable. Task 4 must pass the helper's returned context, never the full source mapping. No commit/push/deploy/publish.

### Task 4: complete
- Implementer: `task-4-analyzer-grounding`; report `task-4-report.md`; status DONE.
- Reviewer: `task-4-independent-review`; report `task-4-review.md`; SPEC_COMPLIANCE=PASS, CODE_QUALITY=APPROVED, P0/P1/P2=0/0/0.
- Review package: `task-4-review-package.md`, SHA-256 `41de7401ca6f961b2825fbbea23d17a8b2e29e9a47286a8512b033e319444ed8`; review SHA-256 `9bfc4da4cfb103887cc2402c3388e3bf063e7bcaa50c2d5f1e24b7f32d07d948`.
- Historical RED m10 RC=1; m11 RC=0 was the existing Task 3 validator control, not fabricated RED. Independent in-memory baseline probe RC=0 confirms old analyzer dropped structured source, omitted evidence_counts, and omitted action_trace from prompt.
- Fresh reviewer m11 RC=0 (16 PASS), m10 RC=0 (46 PASS / 4 Linux-only NOT_RUN), m0 RC=0 (38 checks), m2 RC=0 (33 checks), `git diff --check` RC=0; controller independently read every saved RC and log.
- Independent probes RC=0: builder called once, same context object, hidden `js/tile.js:1` rejected as `source_not_in_context`; complete trace in prompt with zero browser/episode advancement; 15-case evidence matrix and exact 3/1/2 balance; positional compatibility and HTML indentation preserved.
- Current hashes: `analyze.py=38731aade4265af059497ff1ebac82d42149e25896016141a0676e35f3274775`, `m10_analyze.py=54c43523bd436ca1c6dc7ac983c8e64165b8d846798178aab6a9e048f18abf8e`, `m11_evidence.py=7596325c435cb0f5eedd441384c7b1576e9a8c0591902763c57b7a0d8067d381`.
- Not verified: real model adherence, Gradio pixel-level/mobile visual acceptance (reserved for Task 7), Linux-only m10 cases. No commit/push/deploy/publish or credential access.

### Task 6: complete
- Implementer: `task-6-fix-benchmark`; report `task-6-report.md`; status DONE_WITH_CONCERNS (real endpoint unavailable). Task tool was prematurely marked complete by implementation; controller restored it to in_progress until review/ledger gates finished.
- Reviewer: `task-6-independent-review`; report `task-6-review.md`; SPEC_COMPLIANCE=PASS, CODE_QUALITY=APPROVED, P0/P1/P2=0/0/0.
- Review package: `task-6-review-package.md`, SHA-256 `e816667d68255283b66405c56df6370d81e80069f58236db855199bcf431ea05`; review SHA-256 `b5c6def37cf00ba501c9bc72d9b3b3abf0a3a9e1926de2eb20450e78f093efc4`.
- RED: m12 import-failure RC=1 before `benchmark.fixes` existed. Fresh controller/reviewer m12 RC=0 (18/18); fresh controller/reviewer m2 RC=0 (33 PASS); `git diff --check` RC=0.
- Fixed suite SHA-256 `edb211f15b98c29098d454c0b1d61ee8d01453f75c704b71e496f35b5e5c0567`; eight outcomes, complete denominator, attempts_per_sample=1, exact five-field cost delta, per-sample fresh client, all-baseline preflight, sample exceptions retained, endpoint error redaction.
- Fresh real command after boolean `available=False`: RC=2, `not_run: model_config_unavailable`; report has no success-rate key. Controller/reviewer independently read saved RC/logs.
- Independent probe RC=0 additionally covers FileNotFoundError, non-HTTP client failure, wrapped error redaction, schema/timestamps, and strict `error is None`.
- Current hashes: `benchmark/fixes.py=63fc6eb6ac32bed045aab1cbec870bf26801c69ec744d11ce59f18bd33e9e816`, `m12_fix_benchmark.py=29b698147c61354f7aaf9bb1f9bea84bfbb7b5aae9bb06f4b506a21ab1a57aac`, `fixer.py=0497e918404a23ad28c318f11ffa38218a6eaecc68a70a2295dd1cc13134b8bf`.
- Not verified: real model success rate/token cost/repair quality, real three-sample browser baseline/pack, real HTTP failure injection. No commit/push/deploy/publish or credential access.

### Task 5: complete
- Implementer production diff: only `tests/m4_certify.py` and `tools/certify.py`; `task-5-report.md` was not produced, so acceptance relies on the controller-captured diff/RED/GREEN evidence rather than an implementer self-report.
- Reviewer: `task-5-independent-review`; report `task-5-review.md`; SPEC_COMPLIANCE=PASS, CODE_QUALITY=APPROVED, P0/P1/P2=0/0/0. Live two-file diff matched `task-5-final.diff` byte-for-byte; reviewed hashes `m4=409071b9982780f9ebbc0aa4a25849844be1e879fc47f9b0f7850898cc3fb84e`, `certify=1ee9e87a70a78d4afccef5075fbdb605c3e23dd2eed7a6ec03a615cdc5c1eca1`.
- RED m4 RC=1: 12/13 PASS with only the new m11/m12 coverage assertion failing. GREEN m4 RC=0: 13/13 PASS. Fresh reviewer m4 RC=0: 13/13 PASS; `git diff --check` RC=0.
- Independent list probes RC=0: fast 14 steps includes m11/m12; full 16 steps begins with the exact fast list; release A/B each equals full. Audit of all 65 generated tier steps confirms `benchmark.fixes` is absent, so the real model batch remains outside certification.
- Two earlier fast attempts had all 14 step RCs=0 but overall RC=1 because source changed during certification. Controller attribution: the first drift coincided with review-artifact writes; the second was caused by the controller creating `task-7-ui-acceptance.py` while fast was running. `.superpowers` participates in `source_digest()`, so scratch/review/ledger writes can invalidate a green run. Neither attempt is cited as a pass.
- Third fast run `evidence/runs/20261125-211723-fast/`: 14/14 step RC=0, overall RC=0, source before/after both `e1183497f2da905148df6ac9a211aa9569e88b628ec32a4378354e94fd359b73`. Reviewer independently read its 14 logs, including m11 PASS and m12 18 tests OK.
- Ruling: final full/release evidence must be captured only after all source, docs, scratch, review and ledger writes stop; the certifier may write only its ignored `evidence/` outputs. Cost if wrong: another correctly rejected drift run, never a false green.
- No commit/push/deploy/publish, network or credential access. Task 5 is complete; Task 7 still owns final current-tree full certification.

### Task 7: in_progress — fixes/re-review/UI accepted, final full pending
- Current-tree real Chromium UI acceptance: `task-7-ui-acceptance-stable.rc=0`, 13/13 PASS, console/pageerror empty. Coverage includes bundled 2048, real Gradio tiny-clicker upload, blocky scan, repro download/schema, replay, malformed pack rejection, valid evidence display, no HTML entity residue, invalid suggestion removal, rejection disclosure, 390px geometry, positive control and browser errors.
- Artifact: `out/task7-ui/20261126-053811-47564/summary.json`; seven screenshots individually inspected. Mobile baseline 390/390 and positive control 2000/390 are distinguishable. Bad-pack screenshot no longer shows loading; evidence code shows literal quotes; blocky game canvas is rendered.
- Earlier screenshot timing concerns were handled in the acceptance harness by requiring stable text, iframe load, image decode and two animation frames. No Gradio sanitizer was disabled and no product rendering change was made. An early sampling probe began too late and is not cited as proof of the transient mechanism.
- README and `docs/integrate-in-20-lines.md` now document evidence schema/validation limits, rejection disclosure, Linux public-upload boundary, fixed three-sample single-attempt benchmark, current not_run semantics and honest LLM/clue negative result. iframe and key() guidance reconciled with implementation.
- Fresh m7 RC=0, 29/29; `git diff --check` RC=0. Outer submission checklist and labor ledger updated without claiming submission/deployment/Linux acceptance.
- Whole-candidate review package `task-7-final-review-package.md`, SHA-256 `88980feb1af66ecf4196290c508a06be411c7a11e995494425e7a8c12ffc4258`; independent reviewer `task-7-final-independent-reviewer` returned `SPEC_COMPLIANCE=FAIL / CODE_QUALITY=CHANGES_REQUIRED / P0=0 P1=3 P2=1`.
- Final findings: P1-1 upload worker drops `action_trace`; P1-2 analyzer exposes raw endpoint error body; P1-3 model patch path escapes staged; P2-1 replay budget excludes initialization and UI overstates hard interruption. All four reproduced by `task-7-final-review-probes.py`, RC=0.
- Ruling: fix all three P1 release blockers; for P2-1 start the budget at function entry and describe cooperative action-boundary checks honestly, without claiming synchronous browser calls can be forcibly interrupted. Cost if wrong: wording remains weaker than a hard process deadline, which stays explicitly unimplemented.
- One final fix dispatch authorized by the SDD final-review loop; brief `task-7-final-fix-brief.md`. No final full until fixes, scoped re-review, ledger/material updates and every repository/SDD write stop.
- Implementer `task-7-final-fix-implementer` returned DONE_WITH_CONCERNS. Controller read actual code/diff/RED/GREEN logs and independently reran m10 (51 PASS / 4 Linux-only NOT_RUN), m11 (16 PASS), m12 (21 tests OK at that point), m2 (33 PASS), all RC=0; `git diff --check` RC=0.
- Controller found an additional P1-2 sibling leak: `fix()` wrote raw `client.stat.last_error` into notes/UI JSON when no patch was produced. Added real `fix()` regression; RED RC=1 showed both HTTP-body and exception-message markers. Added shared `safe_client_error()` in `playtest/llm.py`; GREEN m12 22 tests OK, m10 51 PASS / 4 NOT_RUN, m2 33 PASS, all RC=0.
- Controller verification report: `task-7-controller-final-fix-verification.md`. Scoped re-review package: `task-7-final-scoped-re-review-package.md`; fresh reviewer `task-7-final-scoped-rereviewer` returned `SPEC_COMPLIANCE=PASS / CODE_QUALITY=APPROVED / P0=0 P1=0 P2=0`, with P1-1/P1-2/P1-3/P2-1/CONTROLLER_NO_PATCH_LEAK all CLOSED. Report `task-7-final-scoped-re-review.md` SHA-256 `b15dc1dc1d71d2e555b411dd81d19dff052df47c55cdf77997f8472ca3ce2f67`.
- Controller freshly read reviewer evidence: m12 22 tests OK RC=0, targeted m10 8 PASS RC=0, empty `git diff --check` RC=0. Scope remains the five final findings, not a replacement for full/release or Linux acceptance.
- Postfix current-tree UI acceptance `task-7-postfix-ui-acceptance-final2.rc=0`, 14/14 PASS; artifacts `out/task7-ui/20261126-063251-48144`. Seven screenshots individually inspected, including distinct real/controlled 2048 captures. Blocky canvas measured 114 non-black samples / 3 colors rather than judged by its dark appearance. Mobile geometry 390/390; positive control 2000/390; console/pageerror empty. Light theme and print were not tested.
- Interrupted full attempt `evidence/runs/20261125-223731-full/` stopped during step 16 and produced no certification report. Its launcher included a stdout file in the `.superpowers` digest scope and left the ModelScope fallback token in the environment. The empty benchmark log cannot establish the endpoint actually used or the cause of the interruption.
- Controller-disclosed defect found while reading the real batch report: `invalid_patch` rows carried only the exception type name (`ValueError`), so an outside reader could not tell "anchor not found" from "patch path outside whitelist". Root cause: `benchmark/fixes.py` mapped every `ValueError` to one opaque label. Fix: added `patch_rejection_code()` with stable codes `anchor_not_unique` / `patch_path_not_allowed` / `patch_path_outside_staged` / `patch_is_noop` / `patch_rejected`, and the row now carries `error_code` next to `error`. The raw message stays out of the report because it embeds source text. TDD: 4 new m12 tests RED (RC=1, `KeyError: 'error_code'`) then GREEN (26 tests OK, RC=0); m10 RC=0, m11 RC=0, m2 RC=0, `git diff --check` RC=0. Evidence: `D:/AI游戏比赛/raw/task7-final-full/m12-reason-code-red.log` and `m12-reason-code-green.log`.
- ModelScope Qwen/Qwen3.5-35B-A3B ran two earlier revisions of the same fixed three-sample suite (one attempt per sample, five regression seeds). First batch: 2/3, `clicker-deadend` had `invalid_patch`, and the original error was retained only as `ValueError`. A separate single-sample diagnostic reproduced zero anchor matches with its own model output. Second batch: 3/3, each success had five regression seeds and zero defects or errors. Original stdout/RC and the second report are archived under `raw/task7-final-full/` outside this worktree. DeepSeek's separate batch logged three HTTP 402 model errors.
- Ruling: report the fixed-suite result as a single-attempt reading with both runs visible (2/3 and 3/3 on a 3-sample suite). Do not present 3/3 as a stable rate, do not average the two runs into a synthetic number, and do not call the suite large enough to support a per-category claim. Cost if wrong: an overclaimed model score in the submission material, which is the exact failure mode the competition rubric punishes.
- Historical full `20261126-023235-full` passed at digest `2073c808…`. After the first report-code change, `full2` stopped on DeepSeek HTTP 402 (step 1, RC=1). `full3` passed 16/16 at digest `45d6299c…`, with 48/48 model-policy episodes using the documented curiosity fallback because the launch command cleared the token before assigning the key. Its result applies to that snapshot's local regression. `full4` reached step 16 with a real-model m0 result and was terminated (RC=137, zero-byte benchmark log, no certification report for that run). The ledger also changed after its start.
- The earlier reason-code classifier interpreted words in diagnostic text as reasons. Real `fix()` plus `run_batch()` tests reproduced two misclassifications (RC=1). `PatchRejected` now carries the code directly from validation, and plain errors use the generic code. Focused m12: 24 tests OK, RC=0. RED/GREEN evidence is under `raw/task7-final-full/`.
- Independent review of the typed patch rejection approved the code and contract. Its test-isolation finding was addressed by guarding both defect rechecks and regression calls in the rejection test.
- Ruling: run the original full certification with model configuration explicitly cleared, as allowed by the plan. Its local regression and the separate live repair batches answer different questions. Freeze every source-digest input before starting, keep stdout/RC outside the worktree, and record the final result in the outer submission checklist and labor ledger.
