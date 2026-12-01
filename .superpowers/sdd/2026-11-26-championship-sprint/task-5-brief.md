# Task 5 实施简报：Wire Evidence Tests into Certification

## 范围与目标

只修改两个文件：

- `D:\AI游戏比赛\repo-upload-safety\tests\m4_certify.py`
- `D:\AI游戏比赛\repo-upload-safety\tools\certify.py`

把已完成并通过独立评审的 `tests/m11_evidence.py` 与 `tests/m12_fix_benchmark.py` 接入生产 `fast` 认证。`full` 与 `release` 必须通过现有 `steps_for()` 继承该列表。绝不把真实模型修复批次命令接入认证。

## 第一步：先写失败断言

在 `tests/m4_certify.py` 的 `main()` 中增加以下断言（按现有测试风格选择位置即可）：

```python
names = [step.name for step in certify.steps_for(root, "fast", sys.executable)]
check("fast 认证覆盖 evidence 与修复评测测试",
      "tests/m11_evidence.py" in names and "tests/m12_fix_benchmark.py" in names,
      str(names))
```

使用临时目录的 `root`。先运行并保留 RED：

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m4_certify.py
```

预期：该断言 FAIL，真实 RC=1；失败原因必须是 FAST_FILES 尚未包含两项，不能是语法或路径错误。RED 日志与 RC 保存到本任务 SDD workspace 的 `task-5-red.log/.rc`。

## 第二步：最小接线

只把下列两项按顺序加入 `tools/certify.py` 的 `FAST_FILES` 末尾：

```python
    "tests/m11_evidence.py",
    "tests/m12_fix_benchmark.py",
```

不改认证器其他逻辑，不新增抽象，不修改 m11/m12 本身。

## 第三步：验证

在 `D:\AI游戏比赛\repo-upload-safety` 运行：

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m4_certify.py
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tools/certify.py fast
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe -c 'from tools.certify import steps_for, ROOT; import sys; print([s.name for s in steps_for(ROOT, "fast", sys.executable)])'
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe -c 'from tools.certify import steps_for, ROOT; import sys; assert all(x in [s.name for s in steps_for(ROOT, "full", sys.executable)] for x in ("tests/m11_evidence.py", "tests/m12_fix_benchmark.py")); print("full_inherits=True")'
```

通过条件：

1. m4 真实 RC=0，无 FAIL。
2. `certify.py fast` 真实 RC=0，所有步骤 RC=0。
3. 新鲜 `evidence/latest.json` 的 `tier=fast`、`ok=true`、`source.sha256 == source.sha256_after`，步骤名同时含 m11/m12，且两项 RC=0。
4. full 的 `steps_for()` 列表含两项。release 无需真实运行；现有实现从同一 `_test_steps()` 派生 A/B 列表，做只读接口核对即可。
5. `git diff --check` RC=0。

## 全局约束

- 不 commit、push、deploy、publish、formal submit。
- 不访问网络、真实模型端点或凭据；不打印环境变量值。
- 不修改、删除其他任务产物；认证器仅按既有机制写 `evidence/`。
- 长命令不接管道；命令结束后直接保存真实 RC，失败日志必须保留。
- 不改动与本任务无关的源码、文档或格式。
- 本任务禁止派生子代理。

## 报告

把完整实施报告写入：

`D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-5-report.md`

报告必须包含：RED/GREEN 命令与真实 RC、最终 diff 摘要、fast 各步骤读数、latest.json 的 source digest 与 m11/m12 RC、full 继承探针、`git diff --check`、未验证项、两个修改文件的 SHA-256。

返回消息仅给状态（DONE / DONE_WITH_CONCERNS / NEEDS_CONTEXT / BLOCKED）、一行测试摘要和疑虑；不要粘贴大段日志。
