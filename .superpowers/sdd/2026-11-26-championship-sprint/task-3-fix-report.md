# Task 3 P1-1 修复报告

## 状态与范围

- **状态：P1-1 已修复，RED/GREEN 与最小探针均取得真实退出码。**
- 仅修改 `playtest/evidence.py` 与 `tests/m11_evidence.py`，并生成本报告及指定的 RED/GREEN 日志、RC 文件。
- 未改 validator、完整文件 context、22000 字符预算或隐藏源码边界；未 commit/push/deploy/publish，未派生子代理，未读取凭据。
- 根因：部分 context 使用 `"\n".join(lines[:len(shown)])`；当最后一个已显示源码行为空字符串时，结果只以一个换行结尾，validator 的 `splitlines()` 会丢弃该已显示空行。

## 精确 diff

```diff
--- a/playtest/evidence.py
+++ b/playtest/evidence.py
@@ -73,6 +73,8 @@
         if shown:
             blocks.append(header + "\n" + "\n".join(shown))
             context[path] = "\n".join(lines[:len(shown)])
+            if lines[len(shown) - 1] == "":
+                context[path] += "\n"
         break
     return "\n\n".join(blocks), context
 
--- a/tests/m11_evidence.py
+++ b/tests/m11_evidence.py
@@ -170,6 +170,20 @@
     assert numbered_sources(sources, limit=0) == ""
 
 
+def test_budget_preserves_displayed_trailing_blank_line():
+    sources = {"game_manager.js": "first\n\nsecret\n", "later.js": "hidden\n"}
+    prefix = "--- game_manager.js ---\n1: first\n2: "
+    text, context = _numbered_sources_with_context(sources, limit=len(prefix))
+    assert text == prefix
+    visible = validate_evidence(source(2, 2, "", path="game_manager.js"), context, TRACE)
+    assert visible.valid, visible
+    assert context == {"game_manager.js": "first\n\n"}
+    expect_invalid(source(3, 3, "secret", path="game_manager.js"),
+                   "source_bad_range", sources=context)
+    expect_invalid(source(1, 1, "hidden", path="later.js"),
+                   "source_not_in_context", sources=context)
+
+
 def test_budget_keeps_whole_later_blocks_when_they_fit():
     sources = {"game.js": "logic\n", "index.html": "<main>\n</main>\n"}
     text, context = _numbered_sources_with_context(sources, limit=1000)
```

修复只在已显示行最后为空时补一个换行，使 context 经 `splitlines()` 后保留原有已显示行数；完整文件仍直接使用原始 `content`。测试同时覆盖可见空行正例、同文件隐藏下一行负例、隐藏文件负例。

## RED 证据

工作目录：`D:\AI游戏比赛\repo-upload-safety`

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m11_evidence.py > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-red.log 2>&1; rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-red.rc; exit "$rc"
```

- **真实 RC=1**。
- 前 12 个既有测试通过；新增测试在 `assert visible.valid, visible` 处失败。
- 失败原文：`AssertionError: EvidenceValidation(valid=False, display='', reason='source_bad_range')`。
- 归因：不是语法错误或夹具错误，而是预算恰好截断在已显示空行后，validator 无法在 context 中找到第 2 行。
- 证据：`.superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-red.log`、`task-3-fix-red.rc`。

## GREEN 证据

### m11

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m11_evidence.py > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m11.log 2>&1; rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m11.rc; exit "$rc"
```

- **真实 RC=0**；16 个测试全部 `PASS`，末行 `m11_evidence: PASS`。
- 新增正例与两个隐藏源码负例均通过。
- 证据：`.superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m11.log`、`task-3-fix-green-m11.rc`。

### m10

```bash
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe tests/m10_analyze.py > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m10.log 2>&1; rc=$?; printf '%s\n' "$rc" > .superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m10.rc; exit "$rc"
```

- **真实 RC=0**；38 个测试 `PASS`，4 个 Linux 专属测试 `NOT_RUN`，末行 `m10_analyze: PASS`。
- 日志含既有 Gradio 6.0 `UserWarning`，未作为失败处理。
- 证据：`.superpowers/sdd/2026-11-26-championship-sprint/task-3-fix-green-m10.log`、`task-3-fix-green-m10.rc`。

### diff 检查

```bash
git diff --check
```

- **真实 RC=0**，无输出。
- 限制：两个目标文件此前即为 untracked，`git diff --check` 不检查 untracked 文件内容；本次另以逆向 diff 还原并核对修复前 SHA-256，确认目标文件只有上述精确增量。

## 评审最小探针复跑

执行命令：`PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe - <<'PY' ... PY`，探针源码如下：

```python
from playtest.evidence import _numbered_sources_with_context, validate_evidence

sources = {"game_manager.js": "first\n\nsecret\n", "later.js": "hidden\n"}
prefix = "--- game_manager.js ---\n1: first\n2: "
text, context = _numbered_sources_with_context(sources, limit=len(prefix))
visible_ref = {"type": "source", "path": "game_manager.js", "line_start": 2,
               "line_end": 2, "excerpt": ""}
hidden_line_ref = {"type": "source", "path": "game_manager.js", "line_start": 3,
                   "line_end": 3, "excerpt": "secret"}
hidden_file_ref = {"type": "source", "path": "later.js", "line_start": 1,
                   "line_end": 1, "excerpt": "hidden"}
visible = validate_evidence(visible_ref, context, [])
hidden_line = validate_evidence(hidden_line_ref, context, [])
hidden_file = validate_evidence(hidden_file_ref, context, [])
print("text_repr=", repr(text))
print("context_repr=", repr(context))
print("context_splitlines=", context["game_manager.js"].splitlines())
print("visible=", visible)
print("hidden_line=", hidden_line)
print("hidden_file=", hidden_file)
assert text == prefix
assert context == {"game_manager.js": "first\n\n"}
assert visible.valid
assert not hidden_line.valid and hidden_line.reason == "source_bad_range"
assert not hidden_file.valid and hidden_file.reason == "source_not_in_context"
print("P1-1 probe: PASS")
```

- **真实 RC=0**。
- 实测输出：

```text
text_repr= '--- game_manager.js ---\n1: first\n2: '
context_repr= {'game_manager.js': 'first\n\n'}
context_splitlines= ['first', '']
visible= EvidenceValidation(valid=True, display='game_manager.js:2-2\n', reason='')
hidden_line= EvidenceValidation(valid=False, display='', reason='source_bad_range')
hidden_file= EvidenceValidation(valid=False, display='', reason='source_not_in_context')
P1-1 probe: PASS
```

## SHA-256

| 文件 | 修复前 SHA-256 | 修复后 SHA-256 |
|---|---|---|
| `playtest/evidence.py` | `7bd3bf9e318d575678f506bfea46d38eb2c0d432bcd1ae083354c5effc220c2b` | `966fb6e64a7f04b698db654453039c35cf16cda4f87ed818d45639ec4d7d4d3d` |
| `tests/m11_evidence.py` | `3fe1ed761702c79ccc2cdf51b132abf001b7c5ca802cf56b5a6817f2564f29f7` | `d73295f93aeada9733987b84fb7c1fa6c16c8fb59a7114617f709f3df9ea27df` |

| 证据文件 | SHA-256 |
|---|---|
| `task-3-fix-red.log` | `594d10c2f630f49184035b28962168aa31008f784770af65c889de5e7aa9e699` |
| `task-3-fix-red.rc` | `4355a46b19d348dc2f57c046f8ef63d4538ebb936000f3c9ee954a27460dd865` |
| `task-3-fix-green-m11.log` | `fa8ddd6be8e66b9ea123a3b3ec544d2d37e7460430a992c5c9d8ba4c278c1e75` |
| `task-3-fix-green-m11.rc` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |
| `task-3-fix-green-m10.log` | `50cc8731791d5516debd486ffaac5d50b93ced6554b32229004dc283776f9824` |
| `task-3-fix-green-m10.rc` | `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa` |

## 限制

- 本次按指定范围运行 m11、m10 和评审最小探针；未额外执行完整浏览器 2048 实玩链路。
- m10 的 4 个 Linux 专属测试在当前 Windows 环境未运行；既有 Gradio 警告仍存在。
- 未修改工作树中其他既有任务文件；未进行提交或发布。
