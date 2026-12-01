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

