# Task 5 Review Package — Certification Wiring

## Binding

- Repository: `D:\AI游戏比赛\repo-upload-safety`
- HEAD: `157941ec35d525adea1d2d53ce5e4485492567e2`
- Branch: `fix/upload-safety-1123`
- No commits created. Review the uncommitted task diff below.
- `tests/m4_certify.py` SHA-256: `409071b9982780f9ebbc0aa4a25849844be1e879fc47f9b0f7850898cc3fb84e`
- `tools/certify.py` SHA-256: `1ee9e87a70a78d4afccef5075fbdb605c3e23dd2eed7a6ec03a615cdc5c1eca1`
- Implementer report was not present when this package was generated; use the brief and controller evidence below. Do not treat that omission as a code defect.

## Requirements

Read `.superpowers/sdd/2026-11-26-championship-sprint/task-5-brief.md`. The task adds m11/m12 to production `fast` certification; `full` and release A/B must inherit them. The real model repair batch must stay outside certification. No other production behavior may change.

## Task Diff

```diff
diff --git a/tests/m4_certify.py b/tests/m4_certify.py
index d9d8b77..ea01b58 100644
--- a/tests/m4_certify.py
+++ b/tests/m4_certify.py
@@ -58,6 +58,11 @@ def main() -> int:
         check("日志哈希与文件一致", hashlib.sha256(first_log.read_bytes()).hexdigest()
               == latest["steps"][0]["log_sha256"], latest["steps"][0]["log_sha256"][:16])
 
+        names = [step.name for step in certify.steps_for(root, "fast", sys.executable)]
+        check("fast 认证覆盖 evidence 与修复评测测试",
+              "tests/m11_evidence.py" in names and "tests/m12_fix_benchmark.py" in names,
+              str(names))
+
     print("\n== 2. 证据目录不许污染源码摘要 ==")
     with tempfile.TemporaryDirectory() as td:
         root = pathlib.Path(td)
diff --git a/tools/certify.py b/tools/certify.py
index c62b3d5..b0a88b5 100644
--- a/tools/certify.py
+++ b/tools/certify.py
@@ -38,6 +38,8 @@ FAST_FILES = (
     "tests/m8_llm_client.py",
     "tests/m9_hashing.py",
     "tests/m10_analyze.py",
+    "tests/m11_evidence.py",
+    "tests/m12_fix_benchmark.py",
 )
 FULL_EXTRA_FILES = (
     "tests/m3_offline.py",
```

## Controller Evidence

- RED: `task-5-red.log` / `.rc`, m4 12/13 PASS, only the new coverage assertion FAIL, RC=1.
- GREEN: `task-5-green-m4.log` / `.rc`, m4 13/13 PASS, RC=0.
- First fast attempt: all 14 steps RC=0 but source changed during run; correctly invalidated. `task-5-fast-attempt1-drift.log`, RC=1.
- Second fast attempt: all 14 steps RC=0 but source changed during run; correctly invalidated. `task-5-fast-attempt2-drift.log`, RC=1. Controller created a scratch UI script during this run and accepts attribution; `.superpowers` participates in `source_digest()`.
- Third fast attempt: `evidence/runs/20261125-211723-fast/`, 14/14 RC=0, overall RC=0. The corresponding latest report at capture had `tier=fast`, `ok=true`, before/after digest both `e1183497f2da905148df6ac9a211aa9569e88b628ec32a4378354e94fd359b73`; m11/m12 both RC=0.
- `task-5-full-inherits.log`: `full_inherits=True`, RC=0.
- `task-5-release-inherits.log`: `release_inherits=True`, `release_A_B_m11_m12=True`, `real_fix_batch_absent=True`, RC=0.
- `git diff --check` RC=0.
- No full/release/real model batch is claimed here.

## Review Contract

Independently read the actual files and run at least m4 plus fast/full/release list probes. Do not modify production code, commit, push, deploy, publish, access network/credentials, or spawn subagents. Write `.superpowers/sdd/2026-11-26-championship-sprint/task-5-review.md` with:

```text
SPEC_COMPLIANCE=PASS|FAIL
CODE_QUALITY=APPROVED|CHANGES_REQUIRED
P0=<n> P1=<n> P2=<n>
```

Every finding needs reproducible file:line evidence and a concrete failure mode. Include commands, real RCs, file hashes checked, and unverified items. Return only verdict, counts, and one-line summary.
