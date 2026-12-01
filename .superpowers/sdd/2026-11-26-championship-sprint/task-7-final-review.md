SPEC_COMPLIANCE=FAIL
CODE_QUALITY=CHANGES_REQUIRED
P0=0 P1=3 P2=1

# Task 7 完整候选独立终审

评审对象：`D:\AI游戏比赛\repo-upload-safety`，HEAD `157941ec35d525adea1d2d53ce5e4485492567e2`。
评审方式：只读生产代码、文档、测试与既有证据；只新增本报告及 `task-7-final-review-*` 评审探针/日志。未运行 full/release 认证，未调用真实模型，未访问凭据，未 commit/push/deploy/publish。

## 结论

发现 **3 个 P1 发布阻断项**和 **1 个 P2**：

1. 上传试玩的 worker 边界丢掉 `action_trace`，导致上传路径的行为证据全部被拒绝。
2. 分析器把模型端点的原始错误体写入降级原因并渲染到 UI，违反错误脱敏要求。
3. 模型生成的补丁路径可逃出 staged 目录并覆盖任意外部文件，违反“只改 staged 副本”的边界。
4. 回放 120 秒预算不是硬截止，也不包含初始化；UI 的“总回放时间……已中止”措辞强于实现。

P0=0 的理由：本次没有证明无需控制模型输出即可远程利用的公共部署入口或即时大规模破坏；候选也尚未公开部署。P1 均已在无模型、无网络、无浏览器的定向探针中复现，必须修复后重新评审。

代码路径均相对于 `D:\AI游戏比赛\repo-upload-safety`。

---

## Findings

### P1-1：上传 worker 丢失 `action_trace`，上传路径无法使用行为证据

- **严重度**：P1，发布阻断。
- **位置**：
  - `playtest/upload.py:536-538`：worker 输出字段白名单没有 `action_trace`。
  - `playtest/upload.py:559-562`：从 worker JSON 重建 `SimpleNamespace`，因此恢复对象也没有该属性。
  - `playtest/analyze.py:83-87`：缺失属性时向模型发送 `"action_trace": []`。
  - `playtest/evidence.py:110-112`：空轨迹统一拒绝为 `behavior_trace_unavailable`。
  - `playtest/ui.py:671-683`：上传成功路径把 `run_upload_trial()` 的结果直接送入 `analyze_game()`。
- **复现/证据**：
  - 评审探针：`D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-7-final-review-probes.py`。
  - 输出：`D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-7-final-review-probes.log:8-25`，RC=0。
  - 探针让真实 `_isolated_trial()` 的 `run_episode` 返回带一条真实形状轨迹的 `EpisodeResult`，只 mock 浏览器启动/清理；随后按 worker 的 JSON 边界恢复并调用真实 `analyze_game()`。
  - 实测：录制结果有轨迹；worker payload 无 `action_trace`；恢复对象无该属性；prompt 中为 `"action_trace": []`；合法 behavior suggestion 得到 `accepted=0 / rejected=1 / behavior_trace_unavailable`。
- **影响**：
  - 绑定规格 `docs/superpowers/specs/2026-11-26-championship-sprint-design.md:71` 要求 `analyze_game()` 把真实轨迹送给模型，没有轨迹时拒绝行为证据。
  - 当前实现诚实拒绝了无依据证据，没有伪造通过；但所有上传游戏都永久失去行为证据能力，跨任务接线不完整。
  - 既有 UI“上传分析完成”只证明分析流程完成，不证明上传路径能保留 behavior evidence，因此不能覆盖此缺陷。
- **最窄修复**：
  - 在 `_isolated_trial()` 的 worker 白名单中序列化 `list(result.action_trace)`，保持现有 recorder row 形状，不额外推进浏览器。
  - 增加一条“worker JSON 往返后上传 episode 的合法 behavior evidence 仍被接受”的回归测试；同时保留空轨迹拒绝测试。

### P1-2：分析器向 UI 暴露模型端点原始错误体

- **严重度**：P1，发布阻断。
- **位置**：
  - `playtest/llm.py:122-131`：`HTTPError` 读取完整响应体并拼入 `last_error`；其他异常也保留 `str(exc)`。
  - `playtest/analyze.py:89-94`：把 `last_error` 截断后作为 `degrade_reason`。
  - `playtest/analyze.py:131-135`：把 `degrade_reason` 插入报告 Markdown。
- **复现/证据**：
  - 同一探针日志 `task-7-final-review-probes.log:27-31`，RC=0。
  - fake client 无网络返回 `None`，并设置合成错误 `HTTPError 401: REVIEW_RAW_BODY_SECRET_MARKER`。
  - 实测 `degrade_reason` 和 `render_report_md()` 输出都包含该 marker。
- **影响**：
  - 直接违反绑定规格 `docs/superpowers/specs/2026-11-26-championship-sprint-design.md:99`：“模型错误只保留安全分类与 HTTP 状态，不公开原始错误体。”
  - 端点错误体可能包含内部细节、请求片段或其他敏感信息；现有 120 字截断不是脱敏。
  - benchmark 路径已经使用 `benchmark/fixes.py:71-79` 的安全分类，说明候选内已有正确范式，但 analyzer/UI 路径未复用。
- **最窄修复**：
  - 为 analyzer 增加与 benchmark 等价的安全错误格式：HTTP 状态或异常类名；不要使用响应体或异常消息正文。
  - 最稳妥的是抽出共享 helper，供 `benchmark/fixes.py` 与 `playtest/analyze.py` 共用，避免两套口径漂移。
  - 增加回归测试：合成原始 body marker 不得出现在 `degrade_reason`、`render_report_md()` 或 UI 输出中。

### P1-3：模型补丁路径可逃出 staged 目录并覆盖外部文件

- **严重度**：P1，发布阻断。
- **位置**：
  - `playtest/fixer.py:157-173`：`path = staged / patch["path"]` 后直接存在性检查、读取和写入，没有绝对路径/`..`/解析后包含关系校验。
  - `playtest/fixer.py:104-109`：`LLMProposer` 直接把模型输出的 `path` 转成字符串。
  - `playtest/fixer.py:141-154`：`stage_sources()` 明确承诺只修改 staged 副本。
  - `benchmark/fixes.py:252-255`：真实模型批次把 `LLMProposer` 接入 `fix()`，形成新的不可信模型输出到文件写入路径。
- **复现/证据**：
  - 同一探针日志 `task-7-final-review-probes.log:33-40`，RC=0。
  - 探针在评审目录的临时子目录中构造原始游戏、staged 区和 `outside.txt`；fake proposer 返回模型可控形状 `{"path": "../../outside.txt", "old": "OUTSIDE_BEFORE", "new": "OUTSIDE_AFTER"}`。
  - 只 mock 浏览器重跑/回归，其余调用真实 `stage_sources()`、`fix()`、`apply_patch()`。
  - 实测：外部文件从 `OUTSIDE_BEFORE` 变为 `OUTSIDE_AFTER`；原始游戏未变；`fix()` 正常返回。真实浏览器验证即使最终判为失败，外部写入也已经发生，不会自动回滚。
- **影响**：
  - 可让模型输出覆盖进程有权限写入的 staged 之外文件，包括夹具、工作树或其他本地数据。
  - 违反 `playtest/fixer.py:14-16` 和 `stage_sources()` 的隔离承诺，也破坏 benchmark 负控与原始样本可信度。
  - 定为 P1 而非 P0：利用需要控制/影响模型补丁输出并触发修复批次；本次没有证明公共上传界面直接暴露该写入原语。
- **最窄修复**：
  - 在 `apply_patch()` 写入前拒绝绝对路径、盘符、反斜杠、空段和 `..`；把目标 resolve 后验证仍位于 `staged.resolve()` 内。
  - 更严格且更简单的做法：要求 `patch["path"]` 必须逐字等于 `stage_sources()` 返回的受信相对路径键之一，再执行包含关系检查。
  - 增加绝对路径、`../`、反斜杠和 staged 内合法路径正对照测试；验证拒绝时外部文件字节不变。

### P2-1：回放“120 秒总截止”是协作式检查，不是硬中断

- **严重度**：P2，不阻断本次发布，但措辞和资源预算语义需修正。
- **位置**：
  - `playtest/trace.py:83-108`：reset、持久状态注入、reboot 和初始读取都发生在 deadline 创建之前。
  - `playtest/trace.py:110-128`：只在动作循环前后检查时间；`env.step()` 和 `_advance()` 同步调用期间无法中断。
  - `playtest/trace.py:173-175`：分类文本称“超过 120 秒总截止时间”。
  - `playtest/ui.py:284-287`：UI 称“总回放时间超过……已中止”。
- **复现/证据**：
  - 同一探针日志 `task-7-final-review-probes.log:41-50`，RC=0。
  - 为不等待真实 120 秒，探针临时把常量缩放为 0.02 秒；fake env 初始化睡 0.04 秒、单步睡 0.06 秒。
  - 实测总耗时约 0.1008 秒后才返回；`timed_out=true`、`replayed=false`、`level=unverified`。即超时分类是安全的，但单步没有被及时中断，初始化也未计入预算。
- **影响**：
  - 不会把超时记录伪装成通过；超时仍归为 `unverified`。
  - 但“总回放时间”和“已中止”暗示了实现不具备的硬时间保证；单个卡住的 `env.step()` 可让调用超过 120 秒预算。
- **最窄修复**：
  - 若只要求诚实语义：把 deadline 起点移到函数入口，并把 UI/分类文案改成“动作循环协作式检查；初始化或单步调用可能超过该预算”。
  - 若产品确实要求硬 120 秒终止：需要在可终止的 worker/进程中执行 reset 与 step，并由父进程强制超时；仅调整文案或循环检查无法提供硬保证。

---

## 已验证事实

### 1. 评审包与候选身份

- 评审包 SHA-256 实测为 `88980feb1af66ecf4196290c508a06be411c7a11e995494425e7a8c12ffc4258`，与任务给定值一致。
- 清单实际包含 **19** 个候选文件哈希；逐一重算全部匹配，`candidate_hash_mismatches=[]`。
- HEAD 实测为 `157941ec35d525adea1d2d53ce5e4485492567e2`。
- 证据：`D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\task-7-final-review-static.log`，RC=0。
- 评审后生产/文档/测试候选哈希未因本评审改变；`git status --short` 只显示候选原有修改和新增文件，没有本评审引入的 tracked 文件修改。

### 2. 新鲜定向测试

使用 `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 ../.venv/Scripts/python.exe`，未运行认证器：

| 测试 | 实测结果 | RC | 证据 |
|---|---|---:|---|
| `tests/m10_analyze.py` | 46 PASS，4 个 Linux-only NOT_RUN，`m10_analyze: PASS` | 0 | `task-7-final-review-m10.log` / `.rc` |
| `tests/m11_evidence.py` | 16 PASS，`m11_evidence: PASS` | 0 | `task-7-final-review-m11.log` / `.rc` |
| `tests/m12_fix_benchmark.py` | 18 tests，`OK` | 0 | `task-7-final-review-m12.log` / `.rc` |
| 评审探针 | 4 项问题全部复现，`ALL_REVIEW_PROBES_REPRODUCED` | 0 | `task-7-final-review-probes.log` / `.rc` |

以上日志和 RC 文件均位于 `D:\AI游戏比赛\repo-upload-safety\.superpowers\sdd\2026-11-26-championship-sprint\`。m10 的两条 Gradio 6 参数迁移 UserWarning 不是测试失败。

### 3. 上传、进程与网络隔离

静态调用链和新鲜 m10 证据支持以下已实现边界：

- worker 环境变量白名单排除模型凭据：`playtest/upload.py:29-34`。
- Windows suspended worker + Job Object；Linux subreaper + seccomp 失败即中止：`playtest/upload.py:565-574` 及对应 m10 测试。
- `_deny_network()` 仅允许 AF_UNIX socket/socketpair，拒绝 IP socket 与 io_uring；上传试玩使用 `sandboxed=True`。
- `UploadSite` 仅服务 staged 文件，阻断外部请求和 WebSocket，并施加限制性 CSP：`playtest/upload.py:479-520`。
- ZIP 拒绝遍历、保留/无效名、链接、特殊文件、非法压缩、超量条目和超体积：`playtest/upload.py:65-101`。
- URL 抓取校验全部解析地址为 global、拒绝重定向/非 identity 编码/凭据/非默认端口，并直接连接已校验数值地址：`playtest/upload.py:116-179`。
- Windows 超时杀子进程、退出清理和坏 ZIP/SSRF/zip bomb 测试通过；4 个 Linux-only 测试在本机 NOT_RUN，不能替代目标 Linux 验收。

### 4. 证据验证与安全渲染

- `_numbered_sources_with_context()` 从同一构建过程生成 prompt 文本和可见 context；只暴露实际显示的完整行/文件：`playtest/evidence.py:38-79`。
- source evidence 校验路径、1-based 整数范围、context 成员关系和逐字 excerpt：`playtest/evidence.py:94-107`。
- behavior evidence 校验非空真实轨迹、连续步号、连续哈希和 changed/unchanged 关系：`playtest/evidence.py:110-140`。
- Task 3 的末尾空行 P1 已由当前 m11 正负对照覆盖，没有复发。
- 报告只渲染核验后的证据，并缩进为代码：`playtest/analyze.py:100-113,142-143`。
- 当前 Gradio `Markdown` 默认 `sanitize_html=True`，UI 未关闭；本次没有复现模型文本作为 HTML 执行。P1-1 是轨迹接线缺失，P1-2 是错误文本泄露，均不是 HTML 执行问题。

### 5. 固定三样本 benchmark

- 冻结 suite 恰为三样本，顺序、seed、query、期望 kind 和基线策略固定：`benchmark/fixes.py:45-49`。
- suite SHA-256 实测/落盘为 `edb211f15b98c29098d454c0b1d61ee8d01453f75c704b71e496f35b5e5c0567`。
- 模型配置不可用或 preflight 失败时写 `not_run`、RC=2、无成功率：`benchmark/fixes.py:160-178,203-215,236-242`。
- 每个样本只调用一次 `fix()`；全部样本进入分母；八类 outcome 固定：`benchmark/fixes.py:28-31,96-115,244-310`。
- 成本 delta 覆盖 calls/failures/prompt tokens/completion tokens/total_ms：`benchmark/fixes.py:82-93`。
- benchmark 错误只保留 HTTP 状态或异常类：`benchmark/fixes.py:71-79,190-196,266-280`。
- 当前 `out/fix-benchmark.json` 为 `status=not_run`、`not_run_reason=model_config_unavailable`、`samples=[]`，没有 `single_attempt_success_rate`。这是“未运行”，不是“成功率 0%”。

### 6. certify fast/full/release 接线

未执行任何 certify 档位，只调用 `steps_for()` 检查命令清单：

- fast：14 步，m11/m12 各 1 次。
- full：16 步，m11/m12 各 1 次，且 full 前缀与 fast 完全相等。
- release：35 步；A/B 各自去掉前缀后与 full 完全相等，因此 m11/m12 各出现 2 次是预期。
- 三档命令均不含真实 `benchmark.fixes` 批次。
- 证据：`task-7-final-review-static.log:4-10`，RC=0。

### 7. 公开措辞与既有证据

- `README.md:15-17` 和 `docs/integrate-in-20-lines.md:104-108` 明确要求 Linux + seccomp、说明目标 Linux 精确字节复验未完成、不宣称公开上线。
- `README.md:60-68,253-311` 区分自带样例与第三方同快照回放，并保留第三方复现限制；没有把全部第三方回放说成 bit-identical。
- `README.md:221-228` 保留历史真实读数 `LLM 0/3` 对 `clue 3/3`，并明确没有可声称的模型试玩增量。
- `README.md:232-249` 将当前真实修复 benchmark 写为 `not_run: model_config_unavailable`，明确不能写成 0%。
- `task-7-ui-acceptance-stable.log` 有 13 PASS，`task-7-ui-acceptance-stable.rc=0`；`out/task7-ui/20261126-053811-47564/summary.json` 的 13 个 case 全部 `ok:true`、`errors:[]`、`status=passed`，390px 正对照确实开火。
- `task-7-m7.log` 为 `29/29 passed`，`task-7-m7.rc=0`。
- `evidence/runs/20261125-211723-fast/` 有 14 份历史 fast 日志；`progress.md` 记录其整体 RC=0、digest `e1183497f2da905148df6ac9a211aa9569e88b628ec32a4378354e94fd359b73`。该目录没有独立 summary JSON，本次将其作为历史证据而非当前绿牌。
- 当前 `evidence/latest.json` 指向较晚的 `20261125-213531-fast`：14 步 RC 虽均为 0，但整体 `ok:false`、`error="source changed during certification"`，且 `sha256 != sha256_after`。本次没有把它表述为当前通过。

---

## 未验证项与评审边界

1. **目标 Linux 精确字节验收仍未完成**。本机为 Windows；m10 的 4 个 Linux-only 测试为 NOT_RUN。Windows Job Object/测试结果不能替代 Linux subreaper + seccomp。
2. **真实模型修复批次未运行**。当前状态只能是 `not_run/model_config_unavailable`；本次没有调用真实模型，也没有测得真实成功率或成本。
3. **final full 未运行**。按任务约定，full 属于 controller，且必须在 P1 修复和复审后进行。
4. **release 档未运行**；公开访问、外部 quickstart 与发布腿不在本次只读终审执行范围。
5. **外部提交/部署未发生**，也没有证据支持“候选已公开部署”的说法。
6. **真实 Chromium 卡死时的硬超时未实测**。P2-1 探针使用 fake env 和缩放常量，证明的是控制流与预算语义，不是真实浏览器性能数据。
7. **真实端点错误体内容未获取**。P1-2 使用合成 marker 复现泄露路径；未访问任何凭据或真实错误响应。

## 重新验收条件

1. 修复 P1-1、P1-2、P1-3，并增加对应负对照/正对照回归测试。
2. 修正或明确 P2-1 的预算语义；若保留“120 秒总截止”的硬承诺，需实现可强制终止的执行边界。
3. 重新运行 m10/m11/m12，确认新增测试真实开火且修复后转绿。
4. 由 controller 在评审/修复文件全部落定后运行 final full，并要求 `source.sha256 == sha256_after`。
5. 注意 `tools/certify.py:52-55,68-90` 只忽略 `evidence/`、`out/` 等目录，**不忽略 `.superpowers/`**。本报告和评审探针/日志已经参与 source digest；final full 前不得再有并行文件写入，否则会再次出现 source drift。

当前判定保持：**SPEC_COMPLIANCE=FAIL / CODE_QUALITY=CHANGES_REQUIRED / P0=0 / P1=3 / P2=1**。
