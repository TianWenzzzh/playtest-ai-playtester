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

