# Task 1 独立评审报告

评审日期：2026-11-26  
评审对象：`fix/upload-safety-1123` 上基于 `157941ec35d525adea1d2d53ce5e4485492567e2` 的未提交上传安全候选  
评审方式：只读代码审查、真实调用链核对、定向测试与既有证据哈希复核；未修改生产源码，未 commit/push/deploy/publish，未派生子代理。

## Verdict

- **SPEC_COMPLIANCE: PASS**（目标 Linux 腿按 brief Step 5 明确记为 `blocked`；此 PASS 不等于 Linux 部署验收通过）
- **CODE_QUALITY: APPROVED**
- **P0: 0**
- **P1: 0**

依据：brief Step 5 允许在 Docker/目标 Linux 不可用时将该腿标为 blocked，且禁止用 Windows 结果替代。当前候选没有未解释的生产代码改动，没有复现出可定为 P0/P1 的错误行为。Windows 与静态调用链证据支持接受候选；当前精确字节的 Linux 验收仍是已知限制。

## 评审范围与身份核对

已完整读取：

- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-1-brief.md`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-1-report.md`
- `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-1-review-package.md`

重新计算候选九文件的 SHA-256，均与 review package 一致：

| 文件 | SHA-256 |
|---|---|
| `Dockerfile` | `34b4ad95555813384dadacd8f8d01dfa9a930d9a8c6e9ad0bf4304400c37023e` |
| `playtest/agent.py` | `3e4775ca6a1c2acbce2b59e08ca224c588e2870fdd3e4389d8a0152924b62c0c` |
| `playtest/analyze.py` | `873d843c3e4baffbc276ab44f24842017c672de714cd7ac45417990d976f4278` |
| `playtest/env.py` | `d65e374295ce64adc0cb860f287270975df86a762923da9471884bab9f439194` |
| `playtest/trace.py` | `2835388d8cf08a65efac4c2e91ed741a4d27d910264b983b9d3f47680ad2f770` |
| `playtest/ui.py` | `10afc54dff01846e4a575930c1b168dfbd487cacb3a4c3f1a036e9baad4a7948` |
| `tests/m10_analyze.py` | `6b6cc0b17439ca017d733497f0d7921a0b00b532c7c80bb590eb27f7e6a399b9` |
| `tests/release_ui.py` | `c7b6128d714862b8906c40556c030bc69a5251eb1012fca42711540e991b9568` |
| `playtest/upload.py` | `5eb7bbc24bbb9bef03af350e71dc63c903d4d4b1712bb3622a76852172174608` |

`git status --short` 的候选生产/测试改动正是上述八个 tracked 文件加未跟踪的 `playtest/upload.py`；其余未跟踪项为既定 planning/spec 文档。没有发现与上传安全任务无关的生产源码改动。

## 六项安全问题的逐项结论

### 1. 上传字节是否可能到达 unsandboxed browser？

**结论：未发现可达路径。**

真实生产调用链：

1. `D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:693-713`：上传或 URL 内容先进入临时 staging，再调用 `_analyze_dir(..., uploaded_entry=index)`。
2. `D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:659-683`：只要 `uploaded_entry` 非空，就走 `run_upload_trial`；只有 bundled game 分支才调用普通 `run_episode`。
3. `D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:526-549`：`_isolated_trial` 以 `offline=site, sandboxed=True` 调用 `run_episode`，并在 `finally` 关闭 browser 和 reap children。
4. `D:\AI游戏比赛\repo-upload-safety\playtest\agent.py:100-116,159-164,192-197`：初始 episode、stagnation diagnose、post-mortem diagnose 都传播同一个 `sandboxed` 值。
5. `D:\AI游戏比赛\repo-upload-safety\playtest\env.py:178-204,283-297`：`sandboxed=True` 使用 `chromium_sandbox=True`，不加 `--no-sandbox`；launch 失败直接重抛，不回退无沙箱。context 同时启用 `offline=True`、禁止 service workers 和 downloads。
6. `D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:479-520`：`UploadSite` 只映射 staging root 内的文件，其他请求 abort，WebSocket 关闭，CSP 禁止 object/form/worker 等外泄通道。

`D:\AI游戏比赛\repo-upload-safety\playtest\agent.py:219-222` 的 `verify_pack` 确实创建默认无沙箱 `BrowserEnv`，但上传 UI 没有调用它；replay 另有 bundled `games/` URL 限制。未找到上传内容进入该函数的调用链。

### 2. URL fetch 是否可能到达非 global 地址或跟随 redirect？

**结论：静态审查未发现绕过；没有复现出 SSRF 或 redirect following。**

- `D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:116-137`：仅接受小写 `http://`/`https://`、默认端口、无凭据 URL；拒绝反斜杠、空白/控制字符和 host 中的 `%`。
- `D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:140-153`：一次 `getaddrinfo` 后检查全部结果；任一地址不是 global，或是 multicast/reserved/site-local/IPv4-mapped 非 global，即整体拒绝。
- `D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:155-171`：连接时直接使用已校验的 numeric address，不再让连接路径解析 host，降低 DNS rebinding 窗口；HTTPS 仍做 hostname 验证。
- `D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:172-185`：使用不自动跟随 redirect 的 `http.client.HTTPConnection`，拒绝全部 3xx，只接受 200 和 identity encoding，正文上限 2 MB。
- `D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:466-476`：URL fetch 在受限 worker 中有 20 秒总超时。

现有测试覆盖 loopback/private 拒绝、credential 拒绝和 direct response 字节保真，但**没有 checked-in 的 302/307 拒绝测试，也没有 mixed public/private DNS 测试**。这两项属于非阻断测试缺口，不构成已复现 P0/P1。

### 3. ZIP entry 是否可能逃出 staging？

**结论：未发现逃逸路径。**

`D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:41-101` 的限制包括：

- ZIP 输入 20 MB、解压声明总量 20 MB、最多 1024 项，仅 stored/deflate。
- 拒绝 backslash、colon、控制字符、空组件、`.`/`..`、尾随空格/点、Windows 保留名、symlink 和特殊文件。
- 对每个组件做 containment 检查；目录显式创建，普通文件使用 `dest.open("xb")`，拒绝覆盖和大小写/短名碰撞型覆盖。
- ZIP 解包在独立 worker 中执行，10 秒超时；Linux 另有 384 MB `RLIMIT_AS`。
- `D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:699-713` 的 staging 本身是 `TemporaryDirectory`，分析结束或异常后清理。

`D:\AI游戏比赛\repo-upload-safety\tests\m10_analyze.py:138-147` 覆盖 `../evil.html` 拒绝，另有 ZIP bomb、非法 ZIP、少见压缩格式和清理测试。没有复现 traversal、symlink、special-file 或 overwrite 逃逸。

### 4. worker/browser descendant 是否可能在 timeout 后存活？

**结论：未发现可复现的 timeout 后存活；Windows 有实测，Linux 当前字节未实测。**

- Windows：`D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:231-335,366-395` 使用 suspended process 创建、先加入 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` Job 再恢复，timeout 时 `TerminateJobObject`，最后关闭 job handle。
- Linux：`D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:188-228,344-365` 枚举 worker 的 descendants/process groups，先 SIGSTOP 防止继续 fork，再 SIGTERM/SIGKILL；trial worker 启动 subreaper，`D:\AI游戏比赛\repo-upload-safety\playtest\upload.py:403-424,547-574` 负责 reap。
- `D:\AI游戏比赛\repo-upload-safety\tests\m10_analyze.py:465` 起的 timeout descendant 测试在本次 Windows m10 中通过；Linux Chromium reap 测试为 `NOT_RUN`。

限制：本次没有可用 Docker/目标 Linux，因此不能把 Windows 的 descendant 测试结果当作 Linux timeout cleanup 证据。该限制已按 brief 记为 blocked，不是代码缺陷复现。

### 5. Gradio 是否可能暴露任意文件或跨会话猜路径下载？

**结论：未发现任意文件读取或跨会话原始文件下载路径。**

- `D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:843-860`：FileData 必须是绝对路径、位于 Gradio cache 内、无 `..`、已在应用上传集合中，并且 resolve 后仍在 cache 内且为普通文件。
- `D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:874-898`：ASGI `_DownloadGuard` 拦截 `/file=`、`/file/`、`/gradio_api/file=`、`/gradio_api/file/`，只允许 `GAMES_DIR` 和 `WORK / packs` 内 resolve-safe 文件；上传 cache/staging 明确不在允许根集合。
- `D:\AI游戏比赛\repo-upload-safety\playtest\ui.py:901-914`：Gradio `allowed_paths` 也仅配置上述两个公开根，非 Linux 只允许回环绑定。
- 检查了本机 Gradio 6.31.0：上传路径按文件内容 SHA-256 命名，上传集合 `upload_file_set` 是 demo-global；deep-link 路由只读写 `deep_links/<hash>/state.json`，未发现另一个任意文件读取入口。

必须如实指出：`upload_file_set` **不是 session-level authorization**，当前实现没有绑定上传会话。但原始文件下载被 `_DownloadGuard` 阻断，缓存路径又是 256-bit content hash；本次没有构造出跨会话敏感文件下载。已有 `D:\AI游戏比赛\repo-upload-safety\tests\m10_analyze.py:346-367,671` 覆盖未登记上传拒绝和 file route 拒绝。 session-bound 授权可作为后续加固，但当前证据不足以定为 P0/P1。

### 6. 实施报告是否把 blocked/not_run 冒充通过，或把 CRLF 等价冒充精确字节 Linux 验收？

**结论：没有发现此类误述。**

`D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-1-report.md` 明确写出：

- 目标 Linux 为 `blocked/reuse_not_proven`，没有用 Windows 结果替代。
- m10 的四个 Linux-only 测试为 `NOT_RUN`。
- `ui.py` 只是 CRLF→LF 归一化，并明确声明逻辑等价不等于 exact-byte Linux acceptance。
- 默认 Docker seccomp 曾导致 Chromium sandbox launch 失败，历史 custom seccomp 通过不能冒充当前补丁字节验收。
- worker 凭据环境只做了静态审查，没有冒充 Linux runtime enumeration。
- 原 Step 4 是 self-review，明确说明未取得独立 second reviewer；本报告即为独立评审补充，不将其倒写为实施者当时已完成的事。

## 验证记录

本次实际执行：

1. `git diff --check`  
   RC=0，无输出。
2. `PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m0_smoke.py`  
   RC=0，末尾输出 `M0 全部通过`。
3. `PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/m10_analyze.py`  
   RC=0，38 PASS，4 个 Linux-only `NOT_RUN`，末尾输出 `m10_analyze: PASS`。
4. 重新计算九文件 SHA-256，全部与 review package 匹配。
5. 复核实施者已有 fast evidence：
   - `evidence/latest.json`：`ok=true`，12/12 steps RC=0。
   - `evidence/runs/20261125-184451-fast/11-tests_m10_analyze.py.log` 的 SHA-256 为 `50cc8731791d5516debd486ffaac5d50b93ced6554b32229004dc283776f9824`，与 `latest.json` 记录一致。
   - 本次未重跑会更新 evidence 的完整 `tools/certify.py fast`；上述是对既有 evidence 的独立复核，不声称是本轮新生成。

测试运行只产生被忽略的临时/输出产物；没有修改生产源码。

## P0/P1 findings

**无。**

没有满足“可复现且值得修复”的 P0/P1。以下限制不应被误报为已通过，也不应被伪装成 P0/P1：

1. 当前精确字节的目标 Linux 验证仍 blocked：non-root UID、seccomp IP denial、AF_UNIX、Chromium sandbox launch、upload E2E、timeout cleanup、worker 无凭据变量均需在目标环境重新取证。
2. Docker 默认 seccomp 与 Chromium sandbox 的历史兼容失败仍是部署约束；候选 fail-closed，不会回退 `--no-sandbox`，但部署侧必须提供可用 seccomp profile。
3. 建议补 checked-in 的 redirect 拒绝、mixed DNS 拒绝、恶意 `file://` 导航测试；当前静态调用链没有显示绕过。
4. Gradio 上传集合是全局注册而非 session 绑定；当前下载 guard 阻断原始文件路由，后续如增加文件输出能力，应同时引入 session-bound 授权。

## 最终结论

接受当前上传安全候选的代码质量，未发现未解决 P0/P1。SPEC 的 blocked 兜底已被诚实执行；但“候选可接受”不能表述为“当前精确字节已完成目标 Linux 验收”或“可直接按 Docker 默认 seccomp 部署”。
