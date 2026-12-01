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

