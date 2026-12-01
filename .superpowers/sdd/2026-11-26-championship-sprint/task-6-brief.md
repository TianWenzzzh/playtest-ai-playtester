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

## 主控补充裁决（与上文冲突时以本节约定的可验证形状为准）

1. 只创建 `benchmark/fixes.py`、`tests/m12_fix_benchmark.py`，只给 `playtest/fixer.py` 的 `LLMProposer` 增加 `PROMPT_VERSION = "fix-proposer/1"`。不改 `llm.py`、浏览器/detector/fixture 或其他模块。
2. `FixSample` 使用 frozen dataclass，字段固定为 `sample_id / game / query / seed / expected_kind / policy`；`SUITE` 是 tuple，依次为 blocky-unwinnable/oracle、maze-softlock/oracle、clicker-deadend/sweep，seed 均为 20261105。游戏 URL 用 `benchmark.run.url_for()`，复用 `CONTROL_BY_KIND` 校验声明。
3. `suite_sha256` 对 `[asdict(s) for s in SUITE]` 的 `json.dumps(..., ensure_ascii=False, sort_keys=True, separators=(",", ":"))` UTF-8 字节取 SHA-256。测试必须钉住具体值，防止 suite 静默漂移。
4. 模型配置检查先于基线浏览器运行；不可用时写完整 `not_run` 报告、RC=2、零 `complete()` 调用、不产成功率。配置探针 client 可作为第一个样本的 fresh client，随后每个样本各建一个新 client；任何样本不得共用前一个样本的 stat。
5. `CallStat.as_dict()` 不提供精确 `total_ms`，只提供四舍五入的 `avg_ms`。成本快照使用 `{**client.stat.as_dict(), "total_ms": client.stat.total_ms}`；`stat_delta` 输出且只输出 `calls / failures / prompt_tokens / completion_tokens / total_ms`。报告不得保存 `last_error`、端点地址、key 或原始错误体。
6. `preflight(samples)` 接收已收集的 baseline 字典列表，至少读取 `sample_id / error / defect_kind / pack / policy / expected_kind / seed / query`。逐项要求：id 唯一且属于 SUITE、policy 等于 CONTROL_BY_KIND[expected_kind]、seed/query 与固定样本一致、error 为空、defect_kind 精确等于 expected_kind、pack 为 dict。返回稳定、可读的问题字符串列表；空列表才允许调用 proposer。测试用 fake baseline，不启动浏览器。
7. baseline 用 `run_episode(..., max_steps=120)`，每个样本先收集齐再统一 preflight；任何坏样本整批不进入 fix。合法 pack 用 `save_pack` 写到 `out/fix-benchmark/packs/<sample_id>.json`，报告只记录相对路径与 pack 的 SHA-256。
8. `run_batch` 的样本级异常边界：`ValueError / FileNotFoundError` → `invalid_patch`；其他异常若该样本 failures 增加或原客户端 `last_error` 非空 → `model_error`，否则 `unexpected_error`。正常返回的 no-patch 也按同一 failures/last_error 规则分流。所有异常都保留样本行，不中断整批。
9. `safe_error(exc)` 只返回 `type(exc).__name__`；若为 HTTPError 则只返回 `HTTP <status>`。客户端已有 last_error 时，报告错误字段只写 `HTTP <status>`（可无歧义提取时）或 `LLMClient`，绝不摘录其文本。
10. `summarize(rows)` 的 outcome_counts 固定包含八类，即使为 0；`total == len(rows) == sum(outcome_counts.values())`；空批次 `single_attempt_success_rate=None`；`attempts_per_sample=1`；绝不出现 `average_rounds`。
11. 报告固定 schema=`playtest-fix-benchmark/1`。status 为 `completed` 或 `not_run`；not_run 必须含 `not_run_reason`，summary 不含成功率键。completed 的 summary 含 `success/total` 对应分子分母和 `single_attempt_success_rate`。每样本保留 seed、五个 regression_seeds、outcome、cost、error、FixResult.to_json()；人工补丁不得进入此批次。
12. 为可测性暴露模块级 `REPORT_PATH = ROOT / "out" / "fix-benchmark.json"` 与 `PACK_DIR = ROOT / "out" / "fix-benchmark" / "packs"`，测试可用临时目录 patch 它们。生产默认路径不得改变。
13. m12 必须先 RED：在 `benchmark.fixes` 尚不存在时 import failure。随后覆盖八种分类、1/3 分母、空批次、成本 delta、suite 哈希、preflight 一样本坏则零 proposer、模型不可用零调用、单样本异常不中断、无原始错误体、completed/not_run 报告字段与 RC。fake client/proposer/fix/baseline 不得产生网络费用。
14. 真实命令的端点可用性只能用 `cfg.available()` 布尔检查，不读/打印环境变量值。若不可用，运行真实 `python -m benchmark.fixes` 并保存 RC=2 的 not_run 报告；若可用，真实批次单独执行并保留所有失败样本，不进入 fast/full。
15. 不修改或删除 `out` 中其他任务产物；测试优先使用临时目录。报告和日志写进本任务 SDD workspace 或规定的 `out/fix-benchmark*`。
