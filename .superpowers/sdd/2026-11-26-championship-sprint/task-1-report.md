# Task 1 报告：验收上传安全候选

## 结论

- 状态：`DONE_WITH_CONCERNS`。
- Windows fast 认证新鲜执行并通过：真实 RC=0，12/12 步骤 RC=0。
- 在已审查的上传安全边界内，本次没有复现 P0/P1；未修改候选源码或测试。
- 目标 Linux 腿：`blocked/reuse_not_proven`。历史 Linux 通过证据对应历史补丁字节；当前 9 个相关文件中 8 个逐字节一致，`playtest/ui.py` 仅 CRLF→LF 规范化后一致。Docker 已卸载，不能对当前精确字节重跑 Linux。
- 本候选可作为继续集成基础；不能据此宣称当前精确字节已完成目标 Linux 验收，也不能宣称默认 Docker seccomp 可运行 Chromium sandbox。
- 未 commit、push、deploy、publish、联系作者或读取凭据；未派生子代理。

## 1. 范围、基线与实际修改

工作目录：`D:\AI游戏比赛\repo-upload-safety`

- 分支：`fix/upload-safety-1123`
- HEAD：`157941ec35d525adea1d2d53ce5e4485492567e2`
- 权威需求：`.superpowers/sdd/2026-11-26-championship-sprint/task-1-brief.md`
- 权威设计：`docs/superpowers/specs/2026-11-26-championship-sprint-design.md`

本实施者的实际文件修改：

| 文件 | 操作 | 说明 |
|---|---|---|
| `.superpowers/sdd/2026-11-26-championship-sprint/task-1-report.md` | 新建 | 本报告；被 `.superpowers/sdd/.gitignore` 忽略，不进入候选 Git diff |
| 候选源码 / 测试 | 未修改 | 没有可复现的需要 TDD 修复的候选 P0/P1 |
| `evidence/latest.json`、`evidence/runs/20261125-184451-fast/*` | 认证工具生成 | 新鲜 fast 证据；`evidence` 不进入源码 digest |
| `D:\AI游戏比赛\task-1-fast-20261125T184451Z.log` | 新鲜执行生成 | fast 外层日志，含真实 RC |
| `D:\AI游戏比赛\task1-patch-replay.*` | 临时目录 | 仅用于历史补丁重放和字节比对，已清理；最终检查无残留 |

接手前主控已完成 `playtest/ui.py` 的纯 CRLF→LF 规范化：58868 bytes、914 CRLF 变为 57954 bytes、0 CRLF；反向变换后逻辑字节相等。本实施者保留该修复，没有再次改写它。

由于用户禁止派生子代理，Step 4 的 independent review 由本实施者按同一问题清单做只读复核；没有取得独立第二人审查，这是证据限制，不冒充独立审查。

## 2. 新鲜 Windows fast 认证（实测）

执行命令：

```bash
PYTHONUTF8=1 ../.venv/Scripts/python.exe tools/certify.py fast
```

真实结果：

- RC=0
- 输出：`certification fast: PASS rc=0`
- 外层日志末尾：`TASK1_FAST_RC=0`
- 开始：`2026-11-25T18:44:51.784571+00:00`
- 结束：`2026-11-25T18:47:57.058568+00:00`
- 环境：Windows 11，Python 3.13.9，`D:\AI游戏比赛\.venv\Scripts\python.exe`
- Git HEAD：`157941ec35d525adea1d2d53ce5e4485492567e2`
- fast 运行时 source SHA-256：`46a1677b178d48007789338c4872997ad24834daa59e3f72d822f5016e1d7c4b`
- fast 前后 source SHA-256 完全相同

证据路径与哈希：

| 证据 | 绝对路径 | SHA-256 |
|---|---|---|
| 外层日志 | `D:\AI游戏比赛\task-1-fast-20261125T184451Z.log` | `f6d0d08e7bd261327a0a6d4cf8ce1ac3666671f0524dde77b8e52965c017232b` |
| 最新报告 | `D:\AI游戏比赛\repo-upload-safety\evidence\latest.json` | `644044fd624a579dd864900a9dbed53e8abb18a23d27af79f5ed0f7951799ffb` |
| m10 日志 | `D:\AI游戏比赛\repo-upload-safety\evidence\runs\20261125-184451-fast\11-tests_m10_analyze.py.log` | `50cc8731791d5516debd486ffaac5d50b93ced6554b32229004dc283776f9824` |

12 个步骤全部 RC=0：

| 步骤 | 日志（相对 `evidence/runs/20261125-184451-fast/`） | 日志 SHA-256 |
|---|---|---|
| `tests/m0_smoke.py` | `01-tests_m0_smoke.py.log` | `3fdcf6fa0d945aa09ef87212bdf44912c1eab17b0b804376c64ff427573b0912` |
| `tests/m1_fallback.py` | `02-tests_m1_fallback.py.log` | `be9a684bf25138c14b1b44ac27bff860f5dc8d5eaa26a43e4a171df2e9821dce` |
| `tests/m2_fix.py` | `03-tests_m2_fix.py.log` | `aad5d42d393e29223ea16bfbb5762c841299960a9843289b192b489858b36453` |
| `tests/m3_mirror_semantics.py` | `04-tests_m3_mirror_semantics.py.log` | `d7fe517fc1b7579415abbf31a1e50f99c2a0ca7481baf1b82fc4cf6adf2cbb6c` |
| `tests/m4_certify.py` | `05-tests_m4_certify.py.log` | `ccba232e415ac278d0cdb39724f69e2006cf01d9c36f541f992afc8ae21b4394` |
| `tests/m5_corpus.py` | `06-tests_m5_corpus.py.log` | `df37ab2ffb0779ad5c5b901e634ebed4868c2b7b87d19081dc30ba348fbbef4c` |
| `tests/m6_benchmark_note.py` | `07-tests_m6_benchmark_note.py.log` | `366ca4037aaa85125eb1080a85e8ee23f038751a28993d57f3bf768f27eda3f2` |
| `tests/m7_outward_wording.py` | `08-tests_m7_outward_wording.py.log` | `52cbb23c00b91ad6729a221de71de9cd3fbe92d67c6c750460dfe36298ee9c22` |
| `tests/m8_llm_client.py` | `09-tests_m8_llm_client.py.log` | `05a4c26ff264f784c29b9b39cff2465a83b881a3cb1b2990f5b1c061bb4c84c3` |
| `tests/m9_hashing.py` | `10-tests_m9_hashing.py.log` | `50cdb51838ad0876229583718e87e7183b3ffe505001b81249e2abfb084287e9` |
| `tests/m10_analyze.py` | `11-tests_m10_analyze.py.log` | `50cc8731791d5516debd486ffaac5d50b93ced6554b32229004dc283776f9824` |
| `tools/corpus.py` | `12-tools_corpus.py.log` | `a0c920fe1a9fc5d85f22701f0f265da2211ff8cc7dadb108aca76ba0e3ea2d17` |

m10 真实汇总：38 PASS、4 NOT_RUN、`m10_analyze: PASS`。4 个 NOT_RUN 均是 Windows 上明确跳过的 Linux-only 用例：

- `test_linux_upload_worker_denies_ip_sockets`
- `test_upload_trial_reaps_chromium_workers`
- `test_linux_upload_worker_subreaper_failure_aborts`
- `test_linux_upload_worker_filter_failure_aborts`

注意：`tools/certify.py:source_digest()` 会包含 `.superpowers` 下文件。本报告是在 fast 后新建，因此它会改变全树 source digest；fast 之后没有改动任何候选源码或测试，9 个候选相关文件的逐文件哈希见第 5 节。这里的 fast digest 是“fast 运行时被测树”的摘要，不是声称包含本报告后的全树摘要。

## 3. 安全复核：问题、证据与结论

以下结论是静态调用链审查加现有测试/定向探针结果，不是形式化证明。

| 审查问题 | file:line 证据 | 测试/探针 | 结论 |
|---|---|---|---|
| 上传字节能否进入 unsandboxed browser？ | `playtest/ui.py:659-713` 上传分析入口；`playtest/upload.py:526-579` 独立 worker、`sandboxed=True`；`playtest/env.py:166-204` sandbox 模式纳入共享浏览器复用条件，sandboxed 时不加 `--no-sandbox`；`playtest/env.py:283-300` offline context、禁 service worker/下载 | `tests/m10_analyze.py:207,268`；无害本地 `file://` 导航探针返回 `file_navigation_blocked=True`、marker 不可读、最终 scheme=https，RC=0 | 未发现上传字节到达 unsandboxed browser 的路径 |
| URL fetch 能否到达非 global 地址或跟随 redirect？ | `playtest/upload.py:116-185`：仅 HTTP/HTTPS 默认端口，拒绝凭据/控制字符/反斜杠；全部 DNS 结果先校验，直接连接数值地址；拒绝 3xx；仅 200 + identity；读取上限 2MB+1 | `tests/m10_analyze.py:132,150,156,221,228`；定向 mock：302 拒绝且不读 body；global+loopback 混合 DNS 在创建 socket 前拒绝；`targeted_security_probes: PASS`，RC=0 | 未发现 SSRF/redirect 绕过 |
| ZIP 条目能否逃出 staging？ | `playtest/upload.py:65-101`：条目数、声明总量、stored/deflate、绝对/穿越/保留名/链接/特殊文件检查，`xb` 防覆盖；Linux 384MB `RLIMIT_AS` | `tests/m10_analyze.py:138,162,196,252,293` | 未发现 ZIP 逃逸路径 |
| worker/browser descendant 能否在超时后存活？ | `playtest/upload.py:188-227,338-400` Linux 进程组/后代树冻结重扫；Windows suspended process + Job Object；`playtest/upload.py:407-463` subreaper 和 seccomp 失败即中止 | `tests/m10_analyze.py:306,439,465,575,630,653`；Windows 超时/正常退出清理通过；历史 Linux Arm B 通过 | 已测超时路径未复现泄漏；当前精确字节的 Linux 复验仍 blocked；父 worker 被 SIGKILL/OOM 不属于已证明范围 |
| Gradio 能否暴露任意文件？ | `playtest/ui.py:843-851` 仅接受本次 demo 注册且解析后位于上传缓存根的文件；`playtest/ui.py:874-898` 下载 guard 仅允许 `games` 与 `out/ui/packs`，拒绝相对路径/词法 `..`/resolve 后越界；`playtest/ui.py:901-914` loopback-only on non-Linux、中间件包住整个 app | `tests/m10_analyze.py:346,671,810`；历史 `tests/release_ui.py:286-290` 上传原件三条路由均 403 | 未发现任意文件下载路径；403 路由不等于按会话授权 |
| worker 是否携带凭据变量？ | `playtest/upload.py:29-34` 静态 allowlist；`playtest/upload.py:338-400` 用 allowlist 构造子进程环境 | allowlist 不含常见 API key/token/cookie/password/private-key 变量；历史 Linux probe 没有实际枚举 worker 环境 | 静态审查通过；目标 Linux 运行时读数缺失，标 blocked，不能写成实测通过 |

补充观察：

- `playtest/ui.py` 的 `upload_file_set` 是 demo 全局集合，不是 session 级授权。当前未发现可猜测/可枚举的跨会话路径泄露，但“按会话上传授权”没有测试证据，保留为未测限制。
- 范围外、未定性为候选 P0/P1：`playtest/fixer.py:156-172` 对 LLM patch 的 `path` 直接做 `staged / patch["path"]`，没有显式 resolve 后根包含检查。该文件不在本上传安全候选修改范围，本次也未证明公开上传/API 攻击者可控制该 path，因此未改；建议另立任务补模型输出路径校验和失败测试。

### P0/P1 清单

- 已复现 P0：0。
- 已复现 P1：0。
- 因没有可复现缺陷，本实施者没有修改 `playtest/upload.py`、`playtest/env.py`、`playtest/ui.py`、`Dockerfile` 或相关测试。

## 4. 历史目标 Linux 证据与可复用性

### 4.1 历史证据文件与哈希

| 证据 | 绝对路径 | SHA-256 |
|---|---|---|
| 历史候选补丁 | `D:\AI游戏比赛\out\submission_1123\playtest-upload-safety-5a917c81852c.patch` | `3a8358aab675715839d4c94457e10d60fff0a5e667fdeecc691622c58543d21d` |
| 补丁摘要 | `D:\AI游戏比赛\out\submission_1123\playtest-upload-safety-5a917c81852c.json` | `d88771c3f1844d865d4828436b8a2d68fb46cc593235395cd235a8be36d75a9e` |
| 容器验收摘要 | `D:\AI游戏比赛\out\submission_1123\process-tree-fix\container-acceptance-5a917c81.json` | `497a1e03baee4a9eb83b9376c2f87e6d2a1760ee5a2b96f6274b03de4b849ec6` |
| 最终容器 probe | `D:\AI游戏比赛\out\submission_1123\process-tree-fix\container-probe-final.json` | `24aa789e00524102ceee16110b8d375e811cbc2e34b17a2f774a92fa409edb6a` |
| Arm B 日志 | `D:\AI游戏比赛\out\submission_1123\process-tree-fix\arm-B-frozen-image.log` | `0ab4380f60633fd2975775bd5c9317241919bbbca7cc405199ced2c4f7e909a0` |
| Arm A 日志 | `D:\AI游戏比赛\out\submission_1123\process-tree-fix\arm-A-frozen-default-seccomp.log` | `4e5a11ee9c987e29f93cf197994398eeb2250acb4678065fe31604f0478f2dd6` |
| Linux UI probe | `D:\AI游戏比赛\out\submission_1123\linux-ui-5a917c81\container-probe.json` | `a6fb9be46168712dd19e58cdbc66882b19d18aca44a8abe0fa7be9231c05491b` |
| Playwright seccomp profile | `D:\AI游戏比赛\out\submission_1123\docker-preflight\playwright-seccomp.json` | `cc3e61cabda6bbc1e53e54d27ba4d55a9d3be829b6dd1a596f4a7b31b1cc7849` |

历史身份：

- base commit：`157941ec35d525adea1d2d53ce5e4485492567e2`
- 历史候选 source digest：`5a917c81852c544b8fa92fcd5c65e6f3633fb33d72316621326a8329f1d9fff3`
- 镜像：`playtest-upload-safety:local`
- image manifest：`sha256:a7992f6cd7733d1054219f73e40eb9d39985e57db9cbe0b90f1f4c772f4f3211`
- image config：`sha256:dff851668cb3fbe53a02b969922b7b85b28458e8e56ac39a363524b4c2829d89`
- 最终 Arm B：`source_mount_used_for_final_arm=false`，容器内 digest 为历史 `5a917c81`
- frozen build RC=0
- 在 `D:\AI游戏比赛\out` 未找到镜像 tar/OCI 产物；只有镜像身份与验收记录，不能独立检查镜像层。

### 4.2 红臂与绿臂必须分开

- Arm A，默认 Docker seccomp：m10 RC=1、sandbox probe RC=1，错误为 `No usable sandbox under default Docker seccomp`。这是红牌，不能描述为通过。
- Arm B，自定义 Playwright seccomp profile：RC=0；m10 41 PASS、1 NOT_RUN；release_ui 21/21；上传原件下载路由 `[403,403,403]`，复现包下载 200；移动端 375px 无横向溢出；无 console/pageerror。
- Arm B behavior probe：UID/GID/EUID 10001、Seccomp mode 2、libseccomp LOADED、Chromium sandbox launched、IP socket errno 97、AF_UNIX OK、HTML/ZIP 各 20 步且无 error、staging 无残留、无 Chromium 残留。
- 历史 probe 没有实际检查 worker 环境中的凭据变量，因此该子项没有直接 Linux 运行时读数。

### 4.3 当前文件与历史补丁逐字节比较（实测）

在 `D:\AI游戏比赛` 下创建隔离临时目录，`git archive HEAD` 后用 `git apply --whitespace=nowarn` 重放历史补丁，重放 RC=0；比较后清理临时目录。

结果：9/9 在 CRLF→LF 规范化后逐字节一致；原始字节 8/9 一致。

| 文件 | 当前 bytes | 历史 bytes | 原始字节一致 | CRLF→LF 后一致 | 当前 SHA-256 | 历史 SHA-256 |
|---|---:|---:|---|---|---|---|
| `Dockerfile` | 883 | 883 | 是 | 是 | `34b4ad95555813384dadacd8f8d01dfa9a930d9a8c6e9ad0bf4304400c37023e` | 同当前 |
| `playtest/agent.py` | 10684 | 10684 | 是 | 是 | `3e4775ca6a1c2acbce2b59e08ca224c588e2870fdd3e4389d8a0152924b62c0c` | 同当前 |
| `playtest/analyze.py` | 6744 | 6744 | 是 | 是 | `873d843c3e4baffbc276ab44f24842017c672de714cd7ac45417990d976f4278` | 同当前 |
| `playtest/env.py` | 27023 | 27023 | 是 | 是 | `d65e374295ce64adc0cb860f287270975df86a762923da9471884bab9f439194` | 同当前 |
| `playtest/trace.py` | 13056 | 13056 | 是 | 是 | `2835388d8cf08a65efac4c2e91ed741a4d27d910264b983b9d3f47680ad2f770` | 同当前 |
| `playtest/ui.py` | 57954 | 58868 | 否 | 是 | `10afc54dff01846e4a575930c1b168dfbd487cacb3a4c3f1a036e9baad4a7948` | `fb4be7c5c7c90bcc5fb636212ccc4e1e51459443dbfc63da4a7de124543acdef` |
| `tests/m10_analyze.py` | 36114 | 36114 | 是 | 是 | `6b6cc0b17439ca017d733497f0d7921a0b00b532c7c80bb590eb27f7e6a399b9` | 同当前 |
| `tests/release_ui.py` | 18976 | 18976 | 是 | 是 | `c7b6128d714862b8906c40556c030bc69a5251eb1012fca42711540e991b9568` | 同当前 |
| `playtest/upload.py` | 25657 | 25657 | 是 | 是 | `5eb7bbc24bbb9bef03af350e71dc63c903d4d4b1712bb3622a76852172174608` | 同当前 |

`playtest/ui.py` 当前 0 CRLF，历史 914 CRLF；差异仅为行尾规范化。全树 source digest 与历史不同还受到当前未跟踪计划/spec/brief 等文档影响，因此本任务用 9 个相关候选文件逐字节比较，而不是只比较全树摘要。

### 4.4 Linux 验收矩阵

| 子项 | 历史 Arm B | 当前精确字节 |
|---|---|---|
| 非 root UID 10001 | 通过 | 历史证据只能复用为历史候选证据 |
| seccomp mode 2 / IP socket 拒绝 | 通过，errno 97 | blocked/reuse_not_proven |
| AF_UNIX 可用 | 通过 | blocked/reuse_not_proven |
| Chromium sandbox launch | 自定义 profile 下通过 | blocked/reuse_not_proven |
| 上传 e2e | 通过 | blocked/reuse_not_proven |
| 超时 descendant 清理 | 历史测试/probe 通过 | blocked/reuse_not_proven |
| worker 无凭据变量 | 未实际枚举 | blocked |
| 默认 Docker seccomp | Arm A 失败 | 已知不兼容；必须配置自定义 profile，且当前无安全降级 |

最终 Linux 结论：`blocked/reuse_not_proven`。逻辑等价不等于用户要求的“当前字节完全相同”；Windows fast 不替代 Linux。

## 5. 候选 diff 解释与最终 Git 检查

以下候选改动均是接手前已有，本实施者只审查、保留，没有新增源码改动。

| 文件 | 当前变化解释 |
|---|---|
| `Dockerfile` | 非 root UID 10001、安装 `libseccomp2`/`tini`、准备 `/app/out` 与 Playwright 浏览器路径；运行时 seccomp profile 仍需外部配置 |
| `playtest/agent.py` | 诊断、episode、post-mortem 传递 `sandboxed`，避免上传试玩后续浏览器复用退回无沙箱 |
| `playtest/analyze.py` | 试玩未完成时不输出“未发现崩溃/报错”等过强结论 |
| `playtest/env.py` | 共享浏览器按 sandbox 模式复用/重启；sandboxed 时启用 Chromium sandbox、offline context、禁 service worker/下载；浏览器路径与不可读路径处理 |
| `playtest/trace.py` | replay 动作数/frame/总时限上限与 pack 校验；超时标 unverified，不伪装位位复现 |
| `playtest/ui.py` | 上传分析走隔离 worker； Gradio 上传缓存校验与下载 guard；非 Linux 仅 loopback；上传/试玩中断措辞；另有主控完成的 CRLF→LF 规范化 |
| `tests/m10_analyze.py` | 上传、SSRF、ZIP、隔离、超时清理、Gradio 下载、replay 上限、缓存清理等回归测试 |
| `tests/release_ui.py` | 上传报告措辞负控、上传原件 403、移动端溢出与 console/pageerror 检查 |
| `playtest/upload.py` | 新上传安全模块；当前未跟踪，所以不出现在 `git diff --stat` |
| `docs/superpowers/plans/2026-11-26-championship-sprint.md`、`docs/superpowers/specs/` | 本赛程计划/权威设计文档，未跟踪；不是运行时代码 |
| `.superpowers/sdd/2026-11-26-championship-sprint/task-1-report.md` | 本报告；被 SDD 本地 `.gitignore` 忽略 |

没有修改 `probe/`、detector 阈值、游戏夹具，也没有为凑绿修改 replay 语义。

最终检查：

```text
$ git diff --check
RC=0

$ git diff --stat
 Dockerfile           |    6 +-
 playtest/agent.py    |   12 +-
 playtest/analyze.py  |    6 +-
 playtest/env.py      |   83 ++-
 playtest/trace.py     |   33 +-
 playtest/ui.py       | 1784 ++++++++++++++++++++++++++++++++------------------------
 tests/m10_analyze.py |  689 ++++++++++++++++++++++++++++++-
 tests/release_ui.py  |   23 +-
 8 files changed, 1731 insertions(+), 905 deletions(-)
RC=0
```

`ui.py` 的 1784 行 raw diff 主要来自 914 个 CRLF→LF；排除行尾噪声后：

```text
$ git diff --ignore-space-at-eol --stat
 Dockerfile           |   6 +-
 playtest/agent.py    |  12 +-
 playtest/analyze.py  |    6 +-
 playtest/env.py      |   83 +++--
 playtest/trace.py     |  33 +-
 playtest/ui.py       |  220 +++++++++-------
 tests/m10_analyze.py |  689 ++++++++++++++++++++++++++++++++++++++++++++++++++++++-
 tests/release_ui.py  |   23 +-
 8 files changed, 949 insertions(+), 123 deletions(-)
RC=0
```

最终状态：

```text
$ git status --short
 M Dockerfile
 M playtest/agent.py
 M playtest/analyze.py
 M playtest/env.py
 M playtest/trace.py
 M playtest/ui.py
 M tests/m10_analyze.py
 M tests/release_ui.py
?? docs/superpowers/plans/2026-11-26-championship-sprint.md
?? docs/superpowers/specs/
?? playtest/upload.py
RC=0
```

报告被 `.superpowers/sdd/.gitignore` 忽略，因此不出现在 `git status --short`。所有可见变化均已解释；没有未解释的候选文件变化。

## 6. 剩余阻塞与未测项

1. 当前精确字节的目标 Linux 复验：`blocked/reuse_not_proven`；Docker 已按要求卸载，不能重装或启动。
2. 默认 Docker seccomp 与 Chromium sandbox 不兼容：Arm A 已实测失败；部署必须提供经验证的自定义 Playwright seccomp profile。
3. worker 凭据变量：只有静态 allowlist 证据，缺少目标 Linux 运行时枚举读数。
4. 按会话上传授权：未测；`upload_file_set` 是 demo 全局集合，不能把下载 403 当作 session isolation。
5. 父服务/worker 被 SIGKILL 或 OOM、启动清理孤儿、优雅/硬重启清理：未实测。
6. 真实等待 1800 秒的缓存过期：未实测；当前只有逻辑/模拟测试。
7. 目标创作者空间部署、同步 evaluate 中止、打印面等权威 spec 中列出的 `not_tested` 项仍保留。
8. 未获得独立第二人审查；本次为禁止子代理条件下的实施者自审。
9. 范围外的 LLM patch path 根包含校验建议另立任务，不在本候选中擅自扩张修改。
