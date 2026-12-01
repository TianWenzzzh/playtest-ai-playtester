SPEC_COMPLIANCE=PASS
CODE_QUALITY=APPROVED
P0=0 P1=0 P2=0

# Task 5 Independent Review

## Scope and identity

- Repository: `D:\AI游戏比赛\repo-upload-safety`
- Branch: `fix/upload-safety-1123`
- HEAD: `157941ec35d525adea1d2d53ce5e4485492567e2`
- Reviewed task diff: only `tests/m4_certify.py` and `tools/certify.py`.
- The live two-file diff matches the controller snapshot `task-5-final.diff` byte-for-byte (`cmp` RC=0).
- Other working-tree changes exist from other tasks; they are outside this Task 5 diff and were not reviewed as Task 5 changes.

## Findings

None. No P0/P1/P2 issue was reproduced.

## Requirement verification

1. **Production `fast` includes m11/m12.** `tools/certify.py:29-43` appends `tests/m11_evidence.py` and `tests/m12_fix_benchmark.py` to `FAST_FILES` in the required order. Independent list probe: 14 fast steps, both names present immediately before `tools/corpus.py`, RC=0.
2. **Regression assertion exists.** `tests/m4_certify.py:61-64` obtains the fast step names from `steps_for()` and asserts both required names. Independent m4 run: 13/13 PASS, RC=0.
3. **`full` inherits fast.** `tools/certify.py:118-136` builds full from `_test_steps()`, which iterates `FAST_FILES` at `tools/certify.py:120-122`. Independent probe: full has 16 steps and its first 14 names exactly equal fast, RC=0.
4. **`release` A/B inherit m11/m12.** `tools/certify.py:137-149` derives both A and B from `_test_steps()`. Independent probe: A and B each exactly equal the 16-step full list; both contain m11/m12, RC=0.
5. **Real model repair batch stays outside certification.** The real batch entrypoint is `benchmark/fixes.py:314-327`; no fast/full/release `Step.command` references `benchmark/fixes.py` or `benchmark.fixes`. Independent audit of all 65 generated steps across the three tiers: `real_fix_batch_absent=True`, RC=0.
6. **No unrelated Task 5 production behavior change.** The reviewed diff contains only the five-line m4 assertion and two `FAST_FILES` entries. `git diff --check` RC=0.

## Commands and real RCs

Working directory for all commands: `D:\AI游戏比赛\repo-upload-safety`.

| Command / check | Real RC | Evidence |
|---|---:|---|
| `git rev-parse --abbrev-ref HEAD && git rev-parse HEAD && git status --short` | 0 | branch/HEAD/status inspected |
| `git diff -- tests/m4_certify.py tools/certify.py` | 0 | live diff inspected |
| `git diff --check` | 0 | `task-5-reviewer-diff-check.log` empty; `.rc=0` |
| Live task diff compared with `task-5-final.diff` using `cmp -s` | 0 | `task-5-reviewer-task-diff-match.rc=0` |
| `sha256sum tests/m4_certify.py tools/certify.py` | 0 | `task-5-reviewer-sha256.log`; `.rc=0` |
| `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 /d/AI游戏比赛/.venv/Scripts/python.exe tests/m4_certify.py` | 0 | 13/13 PASS; `task-5-reviewer-m4.log/.rc` |
| Python `steps_for(ROOT, "fast", sys.executable)` coverage/order probe | 0 | 14 steps; `task-5-reviewer-fast-list.log/.rc` |
| Python `steps_for(ROOT, "full", sys.executable)` inheritance probe | 0 | 16 steps; `task-5-reviewer-full-list.log/.rc` |
| Python `steps_for(ROOT, "release", sys.executable)` A/B probe | 0 | 35 steps; `task-5-reviewer-release-list.log/.rc` |
| Python command audit over fast/full/release for real fix-batch entrypoint | 0 | 65 steps audited; `task-5-reviewer-batch-exclusion.log/.rc` |
| Read-only audit of `evidence/runs/20261125-211723-fast/*.log` | 0 | 14 logs; saved m11 PASS; saved m12 18 tests OK |

Controller evidence independently read: saved RED m4 log/RC shows 12/13 PASS with only the new coverage assertion failing, RC=1; saved GREEN m4 log/RC shows 13/13 PASS, RC=0; both saved drift logs show all 14 step RCs equal to 0 but overall RC=1 due to source drift. The first release-probe attempt log is an AssertionError while release precondition files were absent; the later saved release probe is green. These are consistent with the controller package and are not code defects.

## Hashes checked

SHA-256 values matched the review package exactly:

- `tests/m4_certify.py`: `409071b9982780f9ebbc0aa4a25849844be1e879fc47f9b0f7850898cc3fb84e`
- `tools/certify.py`: `1ee9e87a70a78d4afccef5075fbdb605c3e23dd2eed7a6ec03a615cdc5c1eca1`

## Saved fast evidence inspected

The third fast run directory `evidence/runs/20261125-211723-fast/` contains 14 logs. Its saved m11 log ends with `m11_evidence: PASS`; its saved m12 log reports `Ran 18 tests` and `OK`. This corroborates the controller's m11/m12 step evidence without rerunning the full fast suite.

## Unverified items and limitations

- Per instruction, no new full `fast` certification, `full`, `release`, Chromium UI acceptance, or real model batch was run.
- The historical green `latest.json` snapshot for `20261125-211723-fast` is no longer the current file. At review time, `evidence/latest.json` belonged to a later `20261125-212212-fast` run and showed `ok=false` with `source changed during certification`; therefore the package's historical digest `e1183497f2da905148df6ac9a211aa9569e88b628ec32a4378354e94fd359b73` could not be re-read from `latest.json`. The controller package remains the source for that captured report reading.
- `task-5-green-fast.log/.rc` were transient/unavailable during reviewer checks, so their bytes were not independently verified. The saved third-run step logs were verified instead.
- `.superpowers` is included by `source_digest()` (`tools/certify.py:52-55,68-90`). Reviewer logs/report in the SDD workspace are therefore digest-visible and can invalidate a concurrent certification; this is pre-existing behavior, not a Task 5 diff defect.
- No network, credentials, commit, push, deploy, publish, production edit, or subagent was used.
