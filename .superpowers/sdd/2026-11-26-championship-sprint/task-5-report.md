# Task 5 实施报告

## 结论

- 状态：`DONE_WITH_CONCERNS`。
- 生产改动仅限 `tests/m4_certify.py` 与 `tools/certify.py`，共 7 行新增；未修改 m11/m12、认证器其他逻辑或其他任务源码。
- 独立评审：`SPEC_COMPLIANCE=PASS`、`CODE_QUALITY=APPROVED`、`P0=0 P1=0 P2=0`，报告为 `task-5-review.md`。
- 疑虑仅为共享 worktree 的并发写入：`.superpowers` 参与现有 `source_digest()`，Task 7 与评审产物写入导致多次认证被正确作废。最终 current-tree full 认证由 Task 7 独占，本任务不与其竞争覆盖 `evidence/latest.json`。

## RED：先写失败断言

工作目录：`D:\AI游戏比赛\repo-upload-safety`

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m4_certify.py
```

- 真实 RC：`1`。
- 日志：`.superpowers/sdd/2026-11-26-championship-sprint/task-5-red.log`。
- RC 文件：`.superpowers/sdd/2026-11-26-championship-sprint/task-5-red.rc`。
- 结果：`12/13 PASS`；唯一失败为 `fast 认证覆盖 evidence 与修复评测测试`。
- 失败详情中的 fast 列表只到 `tests/m10_analyze.py` 和 `tools/corpus.py`，明确证明 `FAST_FILES` 尚未包含 m11/m12；不是语法或路径错误。

## GREEN：最小接线与验证

### m4

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m4_certify.py
```

- 最终真实 RC：`0`，`13/13 PASS`，无 `FAIL`。
- 日志：`.superpowers/sdd/2026-11-26-championship-sprint/task-5-green-m4.log`。
- RC 文件：`.superpowers/sdd/2026-11-26-championship-sprint/task-5-green-m4.rc`。

### 生产 fast

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tools/certify.py fast
```

- 第三次尝试真实 RC：`0`，`certification fast: PASS rc=0`，14/14 步骤 RC=0。
- 成功运行目录：`evidence/runs/20261125-211723-fast/`。
- 捕获时 `evidence/latest.json`：`tier=fast`、`ok=true`，`source.sha256 == source.sha256_after == e1183497f2da905148df6ac9a211aa9569e88b628ec32a4378354e94fd359b73`。
- 该历史读数同时记录在 `task-5-review-package.md:57`；独立评审只读核对了该运行目录的 14 份日志。
-  transient 的成功控制台日志随后被后续漂移重试覆盖，但成功运行目录完整保留；后续失败日志均单独保留，未删除。

### fast 各步骤读数（成功运行）

| 步骤 | RC | duration_ms |
|---|---:|---:|
| `tests/m0_smoke.py` | 0 | 53015 |
| `tests/m1_fallback.py` | 0 | 24953 |
| `tests/m2_fix.py` | 0 | 56947 |
| `tests/m3_mirror_semantics.py` | 0 | 386 |
| `tests/m4_certify.py` | 0 | 810 |
| `tests/m5_corpus.py` | 0 | 1285 |
| `tests/m6_benchmark_note.py` | 0 | 413 |
| `tests/m7_outward_wording.py` | 0 | 218 |
| `tests/m8_llm_client.py` | 0 | 1135 |
| `tests/m9_hashing.py` | 0 | 194 |
| `tests/m10_analyze.py` | 0 | 53358 |
| `tests/m11_evidence.py` | 0 | 319 |
| `tests/m12_fix_benchmark.py` | 0 | 370 |
| `tools/corpus.py` | 0 | 167 |

m11 日志：`evidence/runs/20261125-211723-fast/12-tests_m11_evidence.py.log`，结尾 `m11_evidence: PASS`。
m12 日志：`evidence/runs/20261125-211723-fast/13-tests_m12_fix_benchmark.py.log`，`Ran 18 tests`、`OK`。

### 并发漂移记录

在成功绿跑之后，又进行了 6 次 fast 重试，真实 RC 均为 `1`；每次 14 个步骤仍全部 RC=0，但认证器报告 `source changed during certification` 并覆盖旧绿牌。失败日志/RC 保留为：

- `task-5-fast-attempt1-drift.log/.rc`
- `task-5-fast-attempt2-drift.log/.rc`
- `task-5-fast-attempt3-drift.log/.rc`
- `task-5-fast-attempt4-drift.log/.rc`
- `task-5-fast-attempt5-drift.log/.rc`
- `task-5-fast-attempt6-drift.log/.rc`

归因均由窗口内 mtime 与文件名单确认：Task 7 的 HTML、fake UI、验收脚本/日志、`progress.md`，以及 Task 5 评审包/报告和评审探针写入。`.superpowers` 不在现有 `IGNORED_PARTS` 中，因此这些写入会改变源码摘要。这是既有认证器行为，不是本任务两文件接线缺陷。

## fast / full / release 继承探针

### fast 列表

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe -c 'from tools.certify import steps_for, ROOT; import sys; print([s.name for s in steps_for(ROOT, "fast", sys.executable)])'
```

- 真实 RC：`0`。
- 输出：14 个步骤，`tests/m11_evidence.py`、`tests/m12_fix_benchmark.py` 依次位于 `tests/m10_analyze.py` 之后、`tools/corpus.py` 之前。
- 日志/RC：`task-5-fast-steps.log/.rc`。

### full 继承

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe -c 'from tools.certify import steps_for, ROOT; import sys; assert all(x in [s.name for s in steps_for(ROOT, "full", sys.executable)] for x in ("tests/m11_evidence.py", "tests/m12_fix_benchmark.py")); print("full_inherits=True")'
```

- 真实 RC：`0`。
- 输出：`full_inherits=True`。
- 日志/RC：`task-5-full-inherits.log/.rc`。

### release 只读接口核对

使用临时目录创建三个 release precondition 占位文件，仅调用 `steps_for()`，不执行任何步骤。

- 真实 RC：`0`。
- 输出：`release_inherits=True`、`release_A_B_m11_m12=True`、`real_fix_batch_absent=True`。
- 日志/RC：`task-5-release-inherits.log/.rc`。
- 首版探针因未考虑 release 的 `A.`/`B.` 名称前缀而 RC=1，失败证据保留为 `task-5-release-inherits-attempt1.log/.rc`；修正探针断言后通过，未改生产代码。
- 全档位步骤命令审计未引用 `benchmark/fixes.py` 或 `benchmark.fixes`，真实模型修复批次未接入认证。

## 最终 diff 摘要

`tests/m4_certify.py`：在 `main()` 的临时目录 root 上增加 5 行断言，检查 fast 步骤名同时包含 m11/m12。

`tools/certify.py`：在 `FAST_FILES` 末尾按顺序增加 2 项：

```python
    "tests/m11_evidence.py",
    "tests/m12_fix_benchmark.py",
```

`git diff --stat -- tests/m4_certify.py tools/certify.py`：`2 files changed, 7 insertions(+)`。

完整 diff：`.superpowers/sdd/2026-11-26-championship-sprint/task-5-final.diff`，RC=0。

## git diff --check

```bash
git diff --check
```

- 真实 RC：`0`。
- 日志为空：`.superpowers/sdd/2026-11-26-championship-sprint/task-5-diff-check.log`。
- RC 文件：`.superpowers/sdd/2026-11-26-championship-sprint/task-5-diff-check.rc`。

## 修改文件 SHA-256

- `D:\AI游戏比赛\repo-upload-safety\tests\m4_certify.py`：`409071b9982780f9ebbc0aa4a25849844be1e879fc47f9b0f7850898cc3fb84e`
- `D:\AI游戏比赛\repo-upload-safety\tools\certify.py`：`1ee9e87a70a78d4afccef5075fbdb605c3e23dd2eed7a6ec03a615cdc5c1eca1`

哈希日志/RC：`task-5-sha256.log/.rc`，RC=0。

## 未验证项与已知限制

- 按 brief 未真实运行 full/release；只验证了 `steps_for()` 继承与 release A/B 列表。
- 未运行真实模型修复批次，未访问网络、模型端点或凭据。
- 未 commit、push、deploy、publish 或 formal submit。
- 成功 fast 的 `latest.json` 是当时快照；后续并发漂移重试已覆盖当前文件。最终 current-tree full 证据由 Task 7 在全部写入停止后采集，本任务不再用 fast 覆盖其证据。
- 本报告写入 `.superpowers` 后也会参与现有源码摘要；因此 `latest.json` 绑定的是认证完成瞬间的树快照，而不是报告写入后的 SDD 日志状态。
