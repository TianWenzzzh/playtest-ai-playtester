# Task 7 终审修复 · Controller 独立核验

## 当前结论

实现者四项修复已由 controller 现读源码、diff、RED/GREEN 日志并独立重跑；controller 另外发现并修复了 `fix()` 无补丁分支的原始错误文本泄露旁路。独立 scoped re-review 仍在进行；本报告不宣称终审通过或 final full 通过。

- 工作树：`D:\AI游戏比赛\repo-upload-safety`
- branch / HEAD：`fix/upload-safety-1123` / `157941ec35d525adea1d2d53ce5e4485492567e2`
- 未 commit/push/deploy/publish，未调用真实模型，未访问凭据。

## 原四项修复核对

1. P1-1：`playtest/upload.py:539` 序列化 `list(result.action_trace)`；`tests/m10_analyze.py:139-164` 走真实 worker → JSON → analyzer，合法 behavior evidence 接受。
2. P1-2：`playtest/analyze.py` 的降级原因只保留 HTTP 状态或 `LLMClient`；HTTP body 与异常 message marker 不进入报告。
3. P1-3：`playtest/fixer.py:157-180` 强制可信相对路径白名单、词法拒绝与 resolve 后 staged 包含检查；`fix()` 传 `set(sources)`。
4. P2-1：`playtest/trace.py:83` 从函数入口起算预算，初始化后与动作边界检查；UI/分类明确同步调用可能超预算，不再声称硬中止。

## Controller 新鲜回归

所有命令使用 `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe`。

| 命令 | 读数 | RC | 证据 |
|---|---|---:|---|
| `tests/m10_analyze.py` | 51 PASS，4 Linux-only NOT_RUN | 0 | `task-7-controller-verify-m10_analyze.log/.rc` |
| `tests/m11_evidence.py` | 16 PASS | 0 | `task-7-controller-verify-m11_evidence.log/.rc` |
| `tests/m12_fix_benchmark.py` | 21 tests OK（追加旁路测试前） | 0 | `task-7-controller-verify-m12_fix_benchmark.log/.rc` |
| `tests/m2_fix.py` | 33 项 PASS | 0 | `task-7-controller-verify-m2_fix.log/.rc` |
| `git diff --check` | 无输出 | 0 | 同轮命令输出 |

## Controller 追加发现与 TDD

- 发现：`fix()` 在 proposer 无补丁时把 `client.stat.last_error` 原文写入 `FixResult.notes`；UI 备注与 `to_json()` 会继续展示，违反同一错误脱敏规格。
- RED：`tests/m12_fix_benchmark.py` 新增真实 `fix()` 回归；HTTP 401 body 与 ConnectionError message 两类均失败，日志明确显示原始 marker，RC=1。证据 `task-7-controller-fix-no-patch-red.log/.rc`。
- 修复：`playtest/llm.py` 新增共享 `safe_client_error()`；analyzer 与 fixer 使用同一分类边界，benchmark 保持既有等价安全分类。
- GREEN：m12 22 tests OK、m10 51 PASS / 4 NOT_RUN、m2 33 项 PASS，三者 RC=0。证据 `task-7-controller-fix-no-patch-green-*.log/.rc`。

## 待完成

- fresh scoped re-review：`task-7-final-scoped-re-review.md`。
- 根据复审结果收口台账；UI 文案改动需补相关浏览器回归。
- 停止仓内/SDD 全部写入后运行 final full，核对 `latest.ok=true`、`source.sha256 == sha256_after`、所有步骤真实 RC=0。
- 目标 Linux 当前字节复验、真实模型批次、外部发布/正式提交仍未完成。
