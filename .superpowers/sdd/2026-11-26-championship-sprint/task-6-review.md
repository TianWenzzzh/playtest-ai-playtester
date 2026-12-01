# Task 6 独立代码评审：Fixed-Batch Repair Evaluation

## 评审结论

- `SPEC_COMPLIANCE=PASS`
- `CODE_QUALITY=APPROVED`
- `P0=0`
- `P1=0`
- `P2=0`
- 发现：无可复现的 P0/P1/P2 缺陷。
- 一句话结论：Task 6 的固定 suite、整批 preflight、完整分母、单样本异常保留、成本 delta、错误脱敏与 `not_run` 语义均有当前代码和本轮新鲜实测支撑；真实模型成功率与成本保持 `not_verified`。

## 范围与评审基准

- 工作区：`D:\AI游戏比赛\repo-upload-safety`（linked worktree）。
- 完整读取：`task-6-brief.md`、`task-6-report.md`、`task-6-review-package.md`、设计规格 §3.3/§4/§5。
- 完整读取：`benchmark/fixes.py`、`tests/m12_fix_benchmark.py`、`playtest/fixer.py`。
- 接口核对：`benchmark/run.py` 的 `ROOT / CONTROL_BY_KIND / url_for`，`playtest/agent.py` 的 `POLICIES / EpisodeResult / run_episode`，`playtest/llm.py` 的 `LLMConfig / CallStat / LLMClient.complete`，`playtest/trace.py` 的 `save_pack`，`playtest/env.py` 的 `shutdown_browser`。
- 本轮评审未修改源码；未派生子代理；未 commit/push/deploy/publish；未访问网络或真实模型端点；未读取凭据。
- 写入物仅为本报告、`task-6-reviewer-*.log/.rc`，以及按明确要求运行真实不可用批次产生的 `out/fix-benchmark.json`。m2 依授权写入其既有 `out/fix-work/` 测试产物。

### 评审时源码哈希

| 文件 | SHA-256 |
|---|---|
| `benchmark/fixes.py` | `63fc6eb6ac32bed045aab1cbec870bf26801c69ec744d11ce59f18bd33e9e816` |
| `tests/m12_fix_benchmark.py` | `29b698147c61354f7aaf9bb1f9bea84bfbb7b5aae9bb06f4b506a21ab1a57aac` |
| `playtest/fixer.py` | `0497e918404a23ad28c318f11ffa38218a6eaecc68a70a2295dd1cc13134b8bf` |
| 本轮生成的 `out/fix-benchmark.json` | `857f1846e81aba4d2bf63336803e06d5621a5465cc90141e003519ca27494233` |

证据：`task-6-reviewer-sha256.log`，真实 RC=`0`（`task-6-reviewer-sha256.rc`）。

## 本轮命令与真实 RC

以下命令 cwd 均为 `D:\AI游戏比赛\repo-upload-safety`；Python 命令均使用 `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe`。日志直接重定向，未接管道；命令结束后立即保存 shell 真实退出码。

| # | 命令 | 真实 RC | 实测结果 | 证据 |
|---:|---|---:|---|---|
| 1 | `... python.exe tests/m12_fix_benchmark.py` | 0 | 18 tests，全部 OK | `task-6-reviewer-m12.log/.rc` |
| 2 | `... python.exe tests/m2_fix.py` | 0 | 33 个 `PASS`，末行 `M2 修复闭环全部通过` | `task-6-reviewer-m2.log/.rc` |
| 3 | `git diff --check` | 0 | 无输出 | `task-6-reviewer-diff-check.log/.rc` |
| 4 | `... python.exe -c 'from playtest.llm import LLMClient; print("available=" + str(LLMClient().cfg.available()))'` | 0 | `available=False` | `task-6-reviewer-availability.log/.rc` |
| 5 | `... python.exe -m benchmark.fixes` | 2 | `not_run: model_config_unavailable` | `task-6-reviewer-real-not-run.log/.rc` |
| 6 | 内联只读审计 `out/fix-benchmark.json` | 0 | `status=not_run rate_key_absent=True forbidden_keys_absent=True` | `task-6-reviewer-report-safety.log/.rc` |
| 7 | `sha256sum benchmark/fixes.py tests/m12_fix_benchmark.py playtest/fixer.py out/fix-benchmark.json` | 0 | 哈希见上表 | `task-6-reviewer-sha256.log/.rc` |
| 8 | 临时目录内存探针：`FileNotFoundError`、非 HTTP `last_error`、完整 schema、`error is None` | 0 | `probe=OK outcomes=invalid_patch,model_error,success redaction=OK schema=OK error_is_none=OK` | `task-6-reviewer-probe.log/.rc` |

说明：第 5 项 RC=2 是设计要求的结果，不是测试失败。第 4 项只输出了 `cfg.available()` 布尔值，未读取或打印环境变量值。

## 逐项核对

### 1. SUITE、seed、arm、policy、suite_sha256：PASS

- `benchmark/fixes.py:35-49`：`FixSample` 为 frozen dataclass，字段固定；`SUITE` 为 tuple，顺序和值与设计规格完全一致：
  - `blocky-unwinnable / blocky-jump / ?maxgap=6 / 20261105 / unwinnable / oracle`
  - `maze-softlock / maze-exit / ?plant=keywall / 20261105 / softlock / oracle`
  - `clicker-deadend / clicker-quest / ?plant=deadend / 20261105 / ui_dead_end / sweep`
- `benchmark/fixes.py:52-56`：哈希输入严格使用 `[asdict(s) for s in SUITE]`、`ensure_ascii=False`、`sort_keys=True`、`separators=(",", ":")` 的 UTF-8 字节。
- 实测哈希：`edb211f15b98c29098d454c0b1d61ee8d01453f75c704b71e496f35b5e5c0567`，与钉住值一致。
- `tests/m12_fix_benchmark.py:22-30,185-191`：同时钉住完整字段、顺序、具体哈希和 frozen 行为。
- `benchmark/fixes.py:223-225`：实际 baseline URL 通过 `url_for(sample.game, sample.query)` 构造；`benchmark/run.py:75-76` 确认该接口。
- `benchmark/run.py:46-52`：`CONTROL_BY_KIND` 对三种期望 kind 的政策声明分别为 `oracle / oracle / sweep`。

### 2. 不可用、空 suite、坏 baseline：PASS

- `benchmark/fixes.py:203-215`：先创建配置探针 client 并调用 `cfg.available()`；不可用直接写 `not_run` 并返回 2；空 suite 同样返回 2。两个分支均位于 baseline 浏览器循环之前。
- `benchmark/fixes.py:160-178`：`not_run` 基础报告具备完整字段，并显式移除 `single_attempt_success_rate`。
- `tests/m12_fix_benchmark.py:246-265`：不可用分支用 browser guard 防止 `run_episode`，并实测 `complete_calls=0`、`stat.calls=0`、`samples=[]`、无成功率键。
- `tests/m12_fix_benchmark.py:267-275`：空 suite 同样 browser guard，RC=2、`status=not_run`、`not_run_reason=empty_suite`、无成功率键。
- `tests/m12_fix_benchmark.py:217-239`：一个 baseline 的 defect kind 坏掉后，实测 proposer factory 零调用、无 pack 目录、RC=2。
- 本轮真实命令：`available=False` 后 RC=2，`out/fix-benchmark.json:2,14-33` 为 `not_run`、空 samples、无成功率键、`not_run_reason=model_config_unavailable`。
- 零 `complete()` 的真实进程结论由控制流分支与 fake 边界实测共同支撑；未进行网络抓包，详见“未验证项”。

### 3. preflight 的完整闸门与正对照：PASS

- `benchmark/fixes.py:118-153`：
  - ID 重复、未知 ID、缺失样本均拒绝；
  - `expected_kind` 必须为字符串且与固定样本一致；
  - policy 必须等于 `CONTROL_BY_KIND[expected_kind]`；
  - seed/query 必须与固定样本一致；
  - `error is None` 才通过；
  - `defect_kind` 必须精确等于 `expected_kind`；
  - pack 必须为 dict。
- `benchmark/fixes.py:217-242`：三个 baseline 全部收集完毕后才统一 preflight；任何问题都整批返回 2，不进入 proposer。
- `tests/m12_fix_benchmark.py:193-215`：合法正对照通过；逐字段坏样本、重复和缺失均有负控。
- `tests/m12_fix_benchmark.py:217-239`：一样本坏阻止全部 proposer，不是只跳过坏样本。
- 本轮只读探针额外验证 `error=""` 也会被拒绝，符合“必须 `error is None`”而非真值宽松判断。

### 4. 八种 outcome、优先级、完整分母与 RC：PASS

- `benchmark/fixes.py:28-31,59-68`：固定八类；分类优先级严格为 `ok → defect_after → regression.defects → regression.errors → no_patch/unexpected_error`。
- `benchmark/fixes.py:96-115`：`outcome_counts` 始终含八类；`total=len(rows)`；`attempts_per_sample=1`；空批次 rate=None；无 `average_rounds`。
- `tests/m12_fix_benchmark.py:124-160`：覆盖 `FixResult` 的六条自然分支、1/3 分母、八类零值键、空批次与无平均轮次。
- `tests/m12_fix_benchmark.py:339-394`：通过真实 `run_batch` 覆盖 `invalid_patch / model_error / unexpected_error`，并验证异常样本仍进入分母。
- `tests/m12_fix_benchmark.py:354-362`：三样本中两坏一成功仍 RC=0，最终为 `1/3`，证明 completed 不因单样本失败改 RC。
- 本轮探针：`FileNotFoundError / model_error / success` 三行均保留，RC=0，rate=`1/3`。

### 5. fresh client、五个回归 seed、成本 delta 与平均值：PASS

- `benchmark/fixes.py:244-248`：配置探针 client 作为第一个样本 client；后续每个样本调用新的 `client_factory()`，不共享 stat。
- `benchmark/fixes.py:255,288`：每样本固定五个 regression seeds 为 `seed+1 ... seed+5`，调用参数与报告字段一致。
- `benchmark/fixes.py:82-93,248-263`：快照使用 `{**stat.as_dict(), "total_ms": stat.total_ms}`；delta 且仅 delta 输出 `calls / failures / prompt_tokens / completion_tokens / total_ms`。
- `benchmark/fixes.py:102-114`：平均值从每行 `cost` delta 重算，不使用累计 stat。
- `tests/m12_fix_benchmark.py:162-182`：非零累计基线 `calls=10` 等验证五项 delta 精确相减。
- `tests/m12_fix_benchmark.py:277-337`：fake client 初始 `calls=10,total_ms=1000`，三个 fresh client 各增加 `calls=2,total_ms=450`，报告仍为每样本 delta，平均 calls=2；pack 路径和哈希同时核对。

### 6. invalid_patch / model_error / unexpected_error 分流与异常继续：PASS

- `benchmark/fixes.py:257-280`：
  - `ValueError / FileNotFoundError` 优先归 `invalid_patch`；
  - 其他异常按 failures 增量或 `last_error` 非空归 `model_error`，否则 `unexpected_error`；
  - 正常返回的 no-patch 使用同一 model-failure 规则。
- `benchmark/fixes.py:283-299`：异常后仍保存 baseline、追加样本行、打印 outcome，然后继续循环。
- `tests/m12_fix_benchmark.py:339-362`：第一样本 `ValueError`、第三样本 `RuntimeError`，第二样本成功；实际调用列表为三个游戏，结果三行，rate=1/3。
- `tests/m12_fix_benchmark.py:364-394`：no-patch 且 HTTP failure、runtime exception 且 HTTP failure 均归 `model_error`。
- 本轮探针额外覆盖 m12 未单独断言的 `FileNotFoundError`，以及 failures 增加但 `last_error` 无 HTTP 状态时安全标签为 `LLMClient`；均通过。

### 7. 错误脱敏与 result.notes：PASS

- `benchmark/fixes.py:71-79`：`safe_error` 对普通异常只返回异常类名；对 `HTTPError` 只返回 `HTTP <status>`；客户端错误只无歧义提取状态，否则 `LLMClient`。
- `playtest/llm.py:122-131`：真实客户端的 HTTP 错误形状为 `HTTPError <code>: ...`，与 `benchmark/fixes.py:32,77-79` 的状态提取兼容；原始 detail 只存在 client stat。
- `playtest/fixer.py:237-243`：no-patch 的 `FixResult.notes` 会带入 client `last_error`，因此 `benchmark/fixes.py:190-196` 在写报告前将包含原始 `last_error` 的 note 整体替换为安全标签。
- `tests/m12_fix_benchmark.py:364-381`：使用合成原始错误体验证 no-patch 的 `result.notes` 被替换，且完整序列化报告不含错误体或 `last_error`。
- `tests/m12_fix_benchmark.py:397-403`：普通异常、URLError、HTTPError 的 `safe_error` 均不返回异常文本。
- 本轮探针：note 为 `"wrapped: URLError: <合成错误体>"`，报告 note 安全变为 `"LLMClient"`，序列化全文不含合成错误体。
- 本轮真实 `not_run` 报告递归审计：禁止键 `api_key / base_url / last_error / key / token / cookie / password / private_key` 均不存在，RC=0。

### 8. baseline pack、路径与哈希：PASS（真实批次部分未验证）

- `benchmark/fixes.py:282-297`：合法 baseline 通过现有 `save_pack` 写到 `PACK_DIR/<sample_id>.json`；报告只记录相对路径和落盘文件字节的真实 SHA-256。
- `benchmark/fixes.py:26-27,186-187`：生产默认路径为 `out/fix-benchmark.json` 与 `out/fix-benchmark/packs`，报告路径相对 ROOT。
- `playtest/trace.py:197-200`：确认复用现有 `save_pack`，没有另写一套 pack 序列化器。
- `tests/m12_fix_benchmark.py:294-330`：临时目录中实际读回 pack 字节并重算哈希，路径严格为 `out/fix-benchmark/packs/<sample_id>.json`。
- 因模型不可用，本轮真实命令未收集 baseline，故真实三样本 pack 的存在性和哈希为 `not_verified`；fake baseline 的落盘路径/哈希已实测。

### 9. schema、status、timestamps、配置与 prompt version：PASS

- `benchmark/fixes.py:160-178`：固定 schema、status、UTC ISO timestamps、suite hash、model、temperature、max_tokens、timeout_s、prompt_version、preflight、samples、summary。
- `benchmark/fixes.py:301-311`：completed 更新结束时间、样本和含成功率/分子分母的 summary，返回 0。
- `tests/m12_fix_benchmark.py:302-337`：completed 的 schema、状态、suite hash、模型配置、prompt version、preflight、样本和 summary 均有断言。
- 本轮探针额外验证必需字段集合与 `started_at / finished_at` 可被 `datetime.fromisoformat` 解析。
- 本轮真实 `out/fix-benchmark.json:2-33`：所有 not_run 必需字段齐全，`summary` 无成功率键。

### 10. fixer 与越界范围：PASS

- `playtest/fixer.py:62-64`：只新增 `PROMPT_VERSION = "fix-proposer/1"`，`name = "llm"` 不变。
- 本轮 `git diff -- playtest/fixer.py` 相对 HEAD 只有这一行新增；补丁生成逻辑未变。
- `tests/m12_fix_benchmark.py:405-407`：钉住 prompt version 和 proposer name。
- Task 6 专属范围为两个新文件与该一行常量；当前源码哈希与 review package 一致。
- 聚合工作树另有 Task 1/2/4 等既有修改（如 `playtest/agent.py`、`playtest/env.py`、`playtest/trace.py`、`playtest/analyze.py`），不作为 Task 6 越界。`playtest/llm.py`、`benchmark/run.py`、detector、fixture 均无 Task 6 修改；Task 4 报告的 grounding 文件当前哈希也与其交付哈希一致。

### 11. 测试是否真能开火：PASS

- m12 不是只测 mock 自身：mock 仅替换外部 client/proposer/episode/fix 边界，断言对象是当前 `benchmark.fixes` 的分类、汇总、preflight、编排、报告序列化和成本计算。
- 完整分母：`tests/m12_fix_benchmark.py:138-160,339-362` 同时有纯函数 1/3 和真实 `run_batch` 三样本 1/3。
- 空批次：`tests/m12_fix_benchmark.py:267-275` 走真实 `run_batch`，不是只测 `summarize([])`。
- 异常继续：`tests/m12_fix_benchmark.py:339-362` 断言三次 fix 调用、三行结果和 RC=0。
- 错误脱敏：`tests/m12_fix_benchmark.py:364-381` 断言实际生成报告全文，不只是检查 helper 返回值。
- 正对照：合法 baseline 通过、成功样本得到 3/3、m2 真夹具修复判绿。
- 负对照：m2 本轮新鲜跑出 33 个 PASS，包含锚点 0/2 次拒绝、无关改动仍判红、植入回归判红、回归崩溃判红、坏 pack 拒绝与好包接受。
- 历史 RED 证据显示 `benchmark.fixes` 不存在时 import failure；本轮未删除现有模块重放 RED，以遵守只读源码约束。

## 发现台账

| 级别 | 数量 | 结论 |
|---|---:|---|
| P0 | 0 | 无 |
| P1 | 0 | 无 |
| P2 | 0 | 无 |

没有需要列 `file:line / 最小复现 / 影响 / 建议` 的可复现缺陷。上述“未验证项”是评测边界，不作为代码缺陷或假绿依据。

## 未验证项与已知限制

1. **真实模型修复成功率、token 成本、修复质量：`not_verified`。** `cfg.available()` 本轮为 False，按授权未运行真实三样本模型批次。
2. **真实三样本浏览器 baseline/preflight/pack：`not_verified`。** 不可用分支按设计先于浏览器返回；m12 使用 fake baseline 验证编排和临时 pack 落盘，m2 只独立验证现有 blocky 人工修复闭环。
3. **真实 HTTP 失败注入：`not_verified`。** 本轮只使用合成 HTTP 状态和合成错误体验证脱敏，未接触真实端点。
4. **真实进程跨网络零调用计数：未做抓包。** 不可用分支的代码路径在 baseline/proposer 之前返回；m12 browser guard 与 `complete_calls=0/stat.calls=0` 提供边界证据。
5. **历史 RED 未独立重放。** 已读取 review package 的 import-failure RED 证据，但为保持源码只读，没有临时删除 `benchmark/fixes.py`。
6. 未运行 `fast/full` 认证，未执行 commit/push/deploy/publish/formal submit；这些不属于本次 Task 6 独立评审动作。
