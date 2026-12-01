# Task 6 实施报告：固定批次单次修复评测

## 结论

实现完成。纯逻辑与 fake 边界测试全绿；现有修复闭环回归全绿；真实 `python -m benchmark.fixes` 在模型配置不可用时按设计返回 RC=2，并写出 `not_run` 报告。真实模型修复成功率未测量，原因是端点不可用，且本任务禁止访问真实端点。

## 修改文件

仅修改以下三个源码文件：

- 新增 `D:\AI游戏比赛\repo-upload-safety\benchmark\fixes.py`
- 新增 `D:\AI游戏比赛\repo-upload-safety\tests\m12_fix_benchmark.py`
- 修改 `D:\AI游戏比赛\repo-upload-safety\playtest\fixer.py`：只给 `LLMProposer` 增加 `PROMPT_VERSION = "fix-proposer/1"`，未改变补丁生成行为。

另外按任务要求生成：

- `D:\AI游戏比赛\repo-upload-safety\out\fix-benchmark.json`：真实命令产生的 `not_run` 报告。
- 本报告及 `task-6-*` 日志 / `.rc`：均位于本任务 SDD workspace。
- `tests/m2_fix.py` 按既定行为写了 `out/fix-work/` 测试产物；未修改或删除其他任务的 `out` 产物。

未 commit、push、deploy、publish、contact 或 formal submit。

## 设计与接口

- `FixSample` 是 frozen dataclass，字段固定为 `sample_id / game / query / seed / expected_kind / policy`。
- `SUITE` 是 tuple，依次为：
  1. `blocky-unwinnable`：`blocky-jump?maxgap=6`，seed `20261105`，`unwinnable/oracle`
  2. `maze-softlock`：`maze-exit?plant=keywall`，seed `20261105`，`softlock/oracle`
  3. `clicker-deadend`：`clicker-quest?plant=deadend`，seed `20261105`，`ui_dead_end/sweep`
- 游戏 URL 复用 `benchmark.run.url_for()`；preflight 的 policy 声明复用 `CONTROL_BY_KIND`。
- `suite_sha256()` 对 `[asdict(s) for s in SUITE]` 的规范 JSON UTF-8 字节取 SHA-256；m12 钉住具体值，防止 suite 静默漂移。
- 模型配置检查先于浏览器运行。不可用或空 suite 直接写完整 `not_run` 报告并返回 RC=2，不产成功率键。
- 可用时先以 `max_steps=120` 收集全部 baseline，再统一 preflight；任一坏样本都会阻止全部 proposer 调用。
- preflight 校验样本 ID 唯一且属于 SUITE、policy 与 `CONTROL_BY_KIND` 一致、seed/query/expected_kind 与固定样本一致、`error is None`、缺陷 kind 精确匹配、pack 为 dict。
- 合法 baseline pack 复用 `save_pack` 写到 `out/fix-benchmark/packs/<sample_id>.json`；报告只记录相对路径和 pack SHA-256。
- 配置探针 client 作为第一个样本的 fresh client；之后每个样本各建一个新 client，不共享 stat。
- 每个样本调用现有 `fix()`，固定五个 regression seeds 为 `seed + 1` 到 `seed + 5`。
- `ValueError / FileNotFoundError` 归为 `invalid_patch`；其他异常按 failures 增量和 `last_error` 分流为 `model_error / unexpected_error`。正常返回的 no-patch 使用同一 model-error 规则。单样本异常不中断整批。
- `classify_outcome()` 沿用既有三腿判定；八种 outcome 全部进入分母，`attempts_per_sample=1`，不生成 `average_rounds`。
- 成本快照使用 `{**client.stat.as_dict(), "total_ms": client.stat.total_ms}`；`stat_delta()` 只输出 `calls / failures / prompt_tokens / completion_tokens / total_ms`。汇总平均值使用 delta calls，而非累计 calls。
- `safe_error()` 只返回异常类名或 `HTTP <status>`；客户端错误只保留可无歧义提取的 HTTP 状态，否则为 `LLMClient`。`FixResult.to_json()` 的 notes 中若含客户端原始错误文本，也替换为安全标签。
- 报告 schema 固定为 `playtest-fix-benchmark/1`。completed 返回 RC=0（即使单样本修复失败）；not_run 返回 RC=2 且 summary 不含 `single_attempt_success_rate`。

### suite_sha256

```text
edb211f15b98c29098d454c0b1d61ee8d01453f75c704b71e496f35b5e5c0567
```

## RED / GREEN 与真实 RC

所有命令 cwd 均为 `D:\AI游戏比赛\repo-upload-safety`，并设置 `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1`。长命令未接管道，RC 由 shell 在命令结束后直接保存。

### RED：先写 m12， benchmark.fixes 尚不存在

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m12_fix_benchmark.py
```

- 真实 RC：`1`
- 证据：`task-6-red.log`
- RC 文件：`task-6-red.rc`
- 失败原因：`ImportError: cannot import name 'fixes' from 'benchmark'`，符合要求的 import-failure RED。

### GREEN：最终 m12

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m12_fix_benchmark.py
```

- 真实 RC：`0`
- 证据：`task-6-green-m12.log`
- RC 文件：`task-6-green-m12.rc`
- 测试计数：18 个 unittest，全部通过。

调试期间两次中间 GREEN 尝试的失败证据也保留为 `task-6-green-m12-attempt1.log/.rc` 与 `task-6-green-m12-attempt2.log/.rc`（均为 RC=1）。根因分别是测试在临时目录清理后读文件、生产 not_run 仍含 rate 键、手算期望/样本 ID 笔误，以及 unavailable fake 初始 stat 非零；均已修正，最终结果以 `task-6-green-m12.log/.rc` 为准。

### 现有修复闭环回归

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m2_fix.py
```

- 真实 RC：`0`
- 证据：`task-6-green-m2.log`
- RC 文件：`task-6-green-m2.rc`
- 测试计数：33 个 `PASS`；末行 `M2 修复闭环全部通过`。
- 运行时模型配置已先测得不可用，因此 m2 的 LLM 分支不会调用真实端点。

### 安全负控

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m12_fix_benchmark.py SafetyTests BatchTests.test_no_patch_with_client_failure_is_model_error_and_redacts_notes BatchTests.test_runtime_exception_with_http_failure_is_model_error BatchTests.test_sample_exceptions_do_not_interrupt_batch_and_hide_messages
```

- 真实 RC：`0`
- 证据：`task-6-safety-negative.log`
- RC 文件：`task-6-safety-negative.rc`
- 测试计数：5 个，全部通过。
- 负控输入使用合成错误体与合成 HTTP 状态，不涉及真实凭据或端点。断言覆盖：异常文本不进入 `safe_error()`；HTTP 错误只留状态；no-patch 的 `FixResult.notes` 原始客户端错误被替换；异常样本行保留且后续样本继续；报告序列化不含合成错误体。

### 真实 not_run 验证

先仅用布尔探针检查配置：

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe -c 'from playtest.llm import LLMClient; print("available=" + str(LLMClient().cfg.available()))'
```

- 真实 RC：`0`
- 证据：`task-6-availability.log`
- RC 文件：`task-6-availability.rc`
- 输出：`available=False`。未读取、打印或记录任何环境变量值。

在 `available=False` 后运行真实命令：

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe -m benchmark.fixes
```

- 真实 RC：`2`（预期）
- 证据：`task-6-real-not-run.log`
- RC 文件：`task-6-real-not-run.rc`
- 输出：`not_run: model_config_unavailable`
- 实测报告：`out/fix-benchmark.json` 为 `status=not_run`、`not_run_reason=model_config_unavailable`、`samples=[]`、summary 无成功率键。
- 零模型调用：真实命令在配置分支直接返回，未进入 baseline 或 `fix()`；m12 的 fake-client 负控同时实测 `complete_calls=0`、`stat.calls=0`，并以 browser guard 证明未启动基线浏览器。真实进程没有跨进程网络计数，因此“零调用”由真实控制流分支与 fake 边界实测共同支撑，而非网络抓包结论。

真实报告安全审计：

执行内联 Python 递归审计，检查 `out/fix-benchmark.json` 的禁止字段与 not_run 形状：

- 真实 RC：`0`
- 证据：`task-6-real-report-safety.log`
- RC 文件：`task-6-real-report-safety.rc`
- 输出：`status=not_run`、`rate_key_absent=True`、`forbidden_keys_absent=True`。

## 未验证项与已知限制

- 端点不可用，未运行真实三样本模型修复批次；因此没有真实成功率、token 成本或修复质量结论。
- 真实三样本浏览器 baseline/preflight 未在本次真实批次中执行，这是“模型配置先于浏览器”设计的结果。m12 用 fake baseline 覆盖完整 preflight 与 pack 落盘；m2 另外实测了现有浏览器修复闭环。
- 未进行真实模型 HTTP 失败注入；模型错误安全分类由 fake client/proposer/fix 与合成 HTTP 状态验证。
- 未执行 commit/push/deploy/publish/contact/formal submit。

## 当前文件 SHA-256

由 `task-6-sha256.log` 保存，命令真实 RC=`0`（`task-6-sha256.rc`）：

```text
63fc6eb6ac32bed045aab1cbec870bf26801c69ec744d11ce59f18bd33e9e816  benchmark/fixes.py
29b698147c61354f7aaf9bb1f9bea84bfbb7b5aae9bb06f4b506a21ab1a57aac  tests/m12_fix_benchmark.py
0497e918404a23ad28c318f11ffa38218a6eaecc68a70a2295dd1cc13134b8bf  playtest/fixer.py
05aa91ff72d2aa55e1865d715184b6f29e9d03e1e06d6fb7cff7f98ff7a13210  out/fix-benchmark.json
```

`git diff --check -- playtest/fixer.py` 真实 RC=`0`，证据文件为 `task-6-diff-check.rc`。
