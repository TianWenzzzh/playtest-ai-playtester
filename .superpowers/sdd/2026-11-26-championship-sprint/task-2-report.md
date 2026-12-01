# Task 2 实施报告：暴露录制动作轨迹

## 结论

- 状态：DONE
- 工作树：`D:\AI游戏比赛\repo-upload-safety`（linked worktree）
- 分支：`fix/upload-safety-1123`
- BASE：`157941ec35d525adea1d2d53ce5e4485492567e2`
- 实施前 HEAD 与 BASE 一致；Task 1 已有未提交候选 diff 全部保留，未还原、未 commit、未 push。

## 1. RED：先证明接口缺失

在 `tests/m0_smoke.py` 现有“探索器发现缺陷”断言后，按 brief 原样加入 `EpisodeResult.action_trace == res.pack["actions"]` 断言。加入断言时尚未修改 `playtest/agent.py`。

命令：

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m0_smoke.py
```

真实 RC：`1`

完整日志：`D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-2-red.log`

关键输出：

```text
  PASS  探索器发现缺陷  [probes=1]
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m0_smoke.py", line 103, in <module>
    res.action_trace == res.pack["actions"],
    ^^^^^^^^^^^^^^^^^^^^
AttributeError: 'EpisodeResult' object has no attribute 'action_trace'
RC=1
```

失败原因与预期一致：基线缺陷正常开火，新断言因 `EpisodeResult` 尚无 `action_trace` 字段而失败，不是夹具或环境错误。

## 2. 最小实现

`playtest/agent.py` 只做了以下变更：

1. `from dataclasses import dataclass` 改为 `from dataclasses import dataclass, field`。
2. 在 `EpisodeResult` 末尾追加 `action_trace: list[dict[str, Any]] = field(default_factory=list)`。追加到末尾以避免改变既有 positional 参数顺序。
3. 两条正常录制返回路径在构造 `EpisodeResult` 时传入 `action_trace=list(recorder.actions)`。
4. 异常返回路径未传该字段，继续使用独立的空列表默认值。

没有新增或调用任何 `env.step`、`env.read`、`_advance` 或 detector probe；没有修改 `probe/`、detector 阈值、游戏夹具、trace/replay 或 fix 逻辑。

## 3. GREEN：真实退出码与关键输出

### m0 冒烟与确定性

命令：

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m0_smoke.py
```

真实 RC：`0`

完整日志：`D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-2-green-m0.log`

关键输出：

```text
  PASS  探索器发现缺陷  [probes=1]
  PASS  EpisodeResult 暴露原始动作轨迹  [trace=8 pack=8]
  PASS  复现包在新实例里逐帧哈希全等  [8/8]
  PASS  同一 (url, seed, 策略) 两次独立录制 → pack_id 逐字相同  [cee30306021d9582 vs cee30306021d9582 · steps=8/8]
  PASS  可通关变体上零误报  [0/5 误报]
M0 全部通过
RC=0
```

回放校验同时报告 `replayed=true`、`hashes_match=true`、`determinism_class.level=bit_reproducible`。

### m2 修复闭环

命令：

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m2_fix.py
```

真实 RC：`0`

完整日志：`D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-2-green-m2.log`

关键输出：

```text
  PASS  基线开火
  PASS  修复闭环 ok  [缺陷判据不再开火; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
     回归: {"seeds": 5, "defects": {}, "errors": 0}
  PASS  无关改动没有把它判绿  [缺陷仍存在：unwinnable; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
  PASS  真夹具那一次仍然判绿（说明新布尔没被写死成恒红）
  PASS  真实合法包仍被接受（正对照，防恒红把合法包也拒了）
M2 修复闭环全部通过
RC=0
```

## 4. 所有 EpisodeResult 返回路径核对

全仓 `EpisodeResult(` 搜索只发现 `playtest/agent.py` 的三个构造点：

| 返回路径 | 当前代码位置 | action_trace 处理 | 核对结果 |
|---|---|---|---|
| 循环内发现 defect，提前返回 | `playtest/agent.py:172-180` | 构造时 `list(recorder.actions)` | 已覆盖；m0 新断言直接验证此路径，`trace=8 pack=8` |
| 正常循环结束（包括 over/max_steps），返回前可能做 post-mortem | `playtest/agent.py:182-209` | 同一正常构造点传入 `list(recorder.actions)` | 已覆盖；post-mortem 只修改该 result 的 defect/pack，不新增返回点，也不修改 recorder |
| 异常返回 | `playtest/agent.py:211-216` | 不传字段，使用 `field(default_factory=list)` | 已核对；异常结果保持空轨迹默认值 |

`list(recorder.actions)` 是 brief 要求的浅层列表复制；录制已结束，复制过程不推进浏览器，也不改变复现包内容。

## 5. 只属于本任务的 diff 与修改文件

代码 diff 仅包含：

- `tests/m0_smoke.py`：在 baseline defect 断言后新增 4 行 trace 断言。
- `playtest/agent.py`：导入 `field`、追加 dataclass 字段、两条正常构造路径各传入轨迹副本。

`playtest/agent.py` 中已有的 `sandboxed` 参数相关 hunks 属于 Task 1 上传安全候选，不属于本任务，已原样保留。

本任务文件/证据：

- `D:\AI游戏比赛\repo-upload-safety\playtest\agent.py`
- `D:\AI游戏比赛\repo-upload-safety\tests\m0_smoke.py`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-2-report.md`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-2-red.log`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-2-green-m0.log`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-2-green-m2.log`

未修改 `tests/m11_evidence.py`；该文件属于后续 evidence validator 任务，本 brief 只要求新增 m0 trace 断言。

## 6. git diff --check

命令：

```bash
git diff --check
```

真实 RC：`0`，无输出。

## 7. 遗留 concerns

无阻断 concerns。RED/GREEN 均已取得真实退出码；正常录制返回路径无遗漏，异常路径保留空默认；既有确定性、回放和修复闭环回归通过。
