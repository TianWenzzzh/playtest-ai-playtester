# PlayTest 夺冠冲刺设计

## 1. 目标与边界

把 PlayTest 收束成一个可验证的 HTML5 游戏 QA / Fix Agent：创作者上传开发中的游戏，工具给出**有源码或动作轨迹依据**的建议，并把已发现的缺陷固化为初始状态、seed、动作序列和逐帧哈希，随后生成补丁、重跑同一缺陷路径并做其余种子回归。

本次冲刺只做三件互相强化的事：

1. 验收并集成已有上传安全候选，不重写沙箱。
2. 让报告中的每条建议都能回溯到真实源码行或真实试玩动作。
3. 用固定输入批次测真实模型的单次修复能力，完整保留失败分母。

明确不做：游戏引擎、世界模型、运行时 NPC 中间件、多 Agent 对局、三个 demo 共用 runtime、提交前新增 MCP / Skills / REST 服务。trace / replay 已存在，不重做。

## 2. 当前事实与成功标准

正式仓当前 HEAD 为 `157941ec35d525adea1d2d53ce5e4485492567e2`，工作树干净；上传安全候选分支为 `fix/upload-safety-1123`，包含 8 个已修改文件和未跟踪的 `playtest/upload.py`。候选历史 Windows 两跑各 14/14、RC=0，但严格 canonical 配对只有 12/14、RC=1；Docker 清理为 3/8、RC=1。这些红牌不得被描述成全绿。

当前报告 grounding 的实际缺口：

- `analyze.py` 只检查 `code_ref` 非空，不验证文件、行号或内容。
- 公开 tiny clicker 的三条引用全部错误，准确率 0/3。
- 模型输入没有动作序列和动作前后哈希，因此“20 步无变化”没有可核验的动作证据。
- `fix()` 只有一次提议、一次应用和一次回归；没有多轮修复，不能报告平均修复轮次。
- 当前只有一个真实模型补丁成功案例，不能计算成功率。

本次完成的定义：

- 安全候选的目标平台回归有真实 RC 和日志；发现的 P0 / P1 全部关闭或明确阻塞。
- 合法源码引用、合法单步行为引用、合法区间行为引用均可保留；错误行号、越界路径、虚构步骤、矛盾哈希关系全部拒绝，并有正对照防止恒红。
- 报告展示核验后的依据；被拒绝条数可见，不再把未核验引用当证据。
- 固定批次评测在调用模型前验证全部夹具能开火；每个样本都进入分母；空补丁、模型失败、非法补丁、缺陷仍在、回归缺陷、崩溃和成功分别计数。
- 单次成本按样本统计 `calls / failures / prompt_tokens / completion_tokens / total_ms` 的 delta；不把整段耗时叫 TTFT，不编造金额。
- `fast` 认证覆盖新的纯逻辑测试；`full` 不依赖模型凭据；真实模型批次单独运行并落盘。
- README、接入文档、公开措辞和仓外提交物料与实现同口径更新。

## 3. 架构

### 3.1 上传安全

继续使用候选已有边界：

- Windows suspended process + Job Object；Linux subreaper + seccomp。
- ZIP 在受限 worker 中解包，限制路径、条目、压缩方式和解压体积。
- URL 抓取拒绝内网、回环、保留地址、重定向和非 identity 响应。
- 上传试玩走独立 `UploadSite`，Chromium sandbox 开启，网络请求阻断。
- 文件、动作、帧和时长均有上限；失败清理 staging。

公开监听在非 Linux 上只允许回环地址。正式公开部署必须以 Linux + seccomp 环境为前置，不用 Windows 的 Job Object 替代 Linux 网络隔离。

### 3.2 报告证据

新增独立模块 `playtest/evidence.py`，职责只有两件：把已读取的源码组织成带行号的模型上下文；核验模型返回的结构化证据。它不判断优化建议的主观质量，只判断“引用的事实是否存在”。

源码证据：

```json
{"type":"source","path":"js/game_manager.js","line_start":9,"line_end":9,"excerpt":"  this.inputManager.on(\"move\", this.move.bind(this));"}
```

规则：`path` 必须存在于本次实际送给模型的源码映射；行号从 1 开始；范围单调且不越界；`excerpt` 与指定行逐字相等。模型上下文每行显示 `path:line: content`，避免让模型猜行号。

行为证据：

```json
{"type":"behavior","start_step":1,"end_step":3,"relation":"unchanged"}
```

规则：步号从 1 开始；范围必须落在真实 `action_trace` 内；轨迹连续，即后一步 `hash_before == 前一步 hash_after`；`unchanged` 要求范围内每一步 `hash_before == hash_after`；`changed` 要求至少一步发生变化。单步行为使用相同的 `start_step == end_step` 形状。

`EpisodeResult` 增加 `action_trace`，直接序列化 `TraceRecorder.actions`，不额外推进浏览器。`analyze_game()` 把轨迹和统计一起送给模型；没有轨迹时行为证据一律拒绝。缺陷检测仍使用原有独立诊断实例，不在录制实例上做可达性探测。

`Suggestion` 保留面向报告的 `category / problem / suggestion / priority / code_ref`，增加结构化 `evidence` 与核验后的 `evidence_text`。`AnalysisReport` 增加 `rejected_suggestions` 与 `evidence_counts`。报告显示“依据已核验”和可读证据；被拒建议不进入正文，但以数量与原因码披露。

### 3.3 固定批次修复评测

新增 `benchmark/fixes.py`，默认批次固定为：

| sample_id | game / arm | seed | 期望缺陷 | 基线策略 |
|---|---|---:|---|---|
| blocky-unwinnable | blocky-jump / maxgap=6 | 20261105 | unwinnable | oracle |
| maze-softlock | maze-exit / plant=keywall | 20261105 | softlock | oracle |
| clicker-deadend | clicker-quest / plant=deadend | 20261105 | ui_dead_end | sweep |

执行顺序：

1. 检查模型配置可用；不可用返回 RC=2，写 `not_run`，不调用模型、不产成功率。
2. 对全部样本先跑基线，确认缺陷 kind 与复现包存在；任何样本不成立则整批 RC=2，不进入模型评测。
3. 每个样本新建 `LLMClient` 和 `LLMProposer`，记录配置与提示词版本；调用现有 `fix()`。
4. 捕获补丁应用异常并归类为 `invalid_patch`，不得让一个坏样本中断整批。
5. 重跑 witness prefix，再跑固定五个回归 seed；沿用现有三腿判定。
6. 逐样本写结果与成本 delta，最后计算 `single_attempt_success_rate = success / total`。

结果分类固定为：`success / defect_remains / regression_defect / regression_error / no_patch / invalid_patch / model_error / unexpected_error`。人工补丁不进入真实模型批次。报告同时写 `attempts=1`，不写平均修复轮次。

## 4. 数据与安全约束

- 不读取、打印或落盘 API key、token、cookie、密码、私钥。
- 模型错误只保留安全分类与 HTTP 状态，不公开原始错误体。
- 源码引用只允许本次模型上下文中实际出现的 HTML / JS / CSS 文件。
- 行为引用只允许真实录制的动作轨迹，不接受模型自述的哈希。
- 用户上传内容始终视为不可信；报告渲染不得把模型文本当 HTML 执行。
- 不修改 `probe/` 的确定性契约，不改变现有 detector 判据来凑绿。
- 所有 Python 命令使用 `PYTHONUTF8=1`；中文路径不作为命令行参数传给 Python。
- 不主动 commit、push、发帖、部署或正式提交。

## 5. 测试与认证

- `tests/m11_evidence.py`：纯逻辑正负对照，覆盖源码与行为证据、轨迹断裂、范围越界、空轨迹、建议拒绝原因和报告披露。
- `tests/m12_fix_benchmark.py`：纯逻辑评测分类、完整分母、成本 delta、夹具前置失败、模型不可用和正对照；用 fake proposer / client，不产生真实模型费用。
- `tools/certify.py`：把 m11、m12 接入 `FAST_FILES`，使生产认证路径真正执行。
- 安全候选：先 `tests/m10_analyze.py`，再 `tools/certify.py fast`；里程碑跑 `full`。Linux 容器验收记录真实 RC；Windows 只跑允许的本机腿。
- UI：必须构建/启动当前工作树，上传 tiny clicker，查看核验依据、拒绝提示、移动端无横向溢出，并截屏。
- 独立评审：安全 diff 与 grounding / benchmark diff 分开评审，只报可复现缺陷，不报风格偏好。

## 6. 日程与闸门

| 日期 | 交付 | 通过条件 |
|---|---|---|
| 11-26 | 计划、安全候选回归、grounding 红绿测试 | 新测试先红；安全 fast RC=0；P0/P1=0 |
| 11-27 | evidence validator、动作轨迹、报告接线 | m11 RC=0；正例保留；三类负控拒绝；fast RC=0 |
| 11-28 | 固定批次评测与纯逻辑测试 | m12 RC=0；分母完整；无端点时如实 RC=2 |
| 11-29 | 真实模型批次、Windows full、目标 Linux 复验 | 每次命令有 RC 与日志；失败样本保留 |
| 11-30 | README / 文档 / 仓外物料、独立评审 | 主张与实现一致；无未核验引用；评审 P0/P1=0 |
| 12-01 | 冻结、最终 full / release 条件核验、交付回点 | 用户正式提交；不代为发布 |

任何一门失败先修根因，不降低判据。若真实模型端点不可用，固定批次工具仍交付并如实标 `not_run`，但“真实模型单次修复率”这一格保持未测，不能拿人工补丁或历史单例替代。

## 7. 风险与取舍

- **安全候选体量大**：已有约千行 diff，优先独立评审和真实运行，避免叠加重写。
- **严格 canonical 仍有红牌**：保留 12/14、RC=1；不能用普通两跑全绿覆盖它。
- **行为证据只证明轨迹关系**：不自动证明自然语言建议一定正确，因此继续标“AI 建议·供参考”。
- **固定夹具可能不足以代表所有游戏**：报告样本来源和固定 seed，不把它外推为通用修复率。
- **模型批次有成本且可能失败**：失败是分母的一部分；端点不可用时拒绝出成功率。
- **公开上传依赖 Linux 隔离**：未在目标 Linux 闭合前，不把候选描述为已公开上线。
