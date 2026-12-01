# PlayTest 架构与证据边界

## 一条主链

```mermaid
flowchart LR
  G[HTML5 游戏] --> P[probe 垫片<br/>virtual_clock / seeded_random / probe.js]
  P --> E[run_episode<br/>观察→决策→执行→反馈]
  E --> RT[AgentRuntime<br/>节点检查点 / 幂等 / 单写者]
  RT --> D{缺陷?}
  D -- 是 --> R[复现包<br/>初始状态+种子+动作序列]
  D -- 否 --> S[未开火<br/>只报本次视界]
  R --> V[replay<br/>新建实例逐帧哈希]
  V --> A[analyze<br/>确定性结论 + 证据核验后的模型建议]
  A --> H[人工审批<br/>diff / 风险 / 批准 / 回退]
  H --> F[fix + regression<br/>最多 3 次执行反馈]
  F --> MEM[精确证据记忆<br/>同源码+包+签名+版本]
  MEM -. 只作提示 .-> H
  F --> TR[TraceLog<br/>policy / tool trace 分页]
  A --> RS[RunStore<br/>计划 / 工具 / 状态 / 证据 / 产物]
  RS --> X[Markdown / JSON 导出]
  RS --> C[运行对比 / Issue 草稿]
  EV[离线 Harness Evolver<br/>train/val/test + 四门] -. 人工晋升 .-> H
```

## 三层职责

| 层 | 代码 | 职责 | 不做什么 |
|---|---|---|---|
| 确定性内核 | `playtest/agent.py`、`playtest/env.py`、`playtest/trace.py` | 录制、复现包、逐帧哈希、回放 | 不调用模型、不判断建议对不对 |
| Agent 编排 | `playtest/analyze.py`、`playtest/llm.py`、`playtest/evidence.py` | 试玩观察、源码上下文、模型建议、证据核验 | 不把未核验建议包装成事实 |
| 持久运行时 | `playtest/runtime.py`、`playtest/cli.py` | 显式任务图、节点检查点、幂等键、能力授权、单写者租约、取消与续跑 | 不拿旧摘要冒充新输入，不重复已完成副作用 |
| 记忆与 trace | `playtest/memory.py` | 精确证据记忆、完整 policy/tool trace、分页读取 | 记忆只作提示，不绕过审批与本次复验 |
| 离线演进 | `playtest/evolver.py` | 只演进 prompt/policy 配置；train/validation/test 分离；leakage/cost/regression/complexity 四门 | 不改游戏或判据，不自动部署，晋升必须人工批准 |
| 工作台 | `playtest/ui.py`、`playtest/runs.py`、`playtest/export.py`、`playtest/issues.py`、`playtest/approvals.py` | 单入口对话、运行时间线、历史/对比、报告与 Issue 草稿导出、补丁审批 | 不重跑浏览器、不伪造成功、不自动创建远端 Issue |

## 五个不可让步的边界

1. **复现包只在逐帧哈希全等时算有效**；换输入快照就是换 `pack_id`，不是“机器不稳”。
2. **模型建议只展示引用已核验的源码或动作轨迹**；未通过整条丢弃，只披露拒绝数量与原因。
3. **默认 seccomp 臂的 `No usable sandbox` 是真实 rc=1**，不用 `--no-sandbox` 换绿；
   官方 Playwright profile 臂通过不等于默认臂通过。
4. **记忆命中不是结论**：只在同源码摘要、同复现包、同缺陷签名、同工具版本时作为提示，
   仍须人工审批并在本次执行里重新复验。
5. **Harness Evolver 不自动部署**：test split 只在四门通过后对最终候选跑一次；
   晋升必须写明人工批准人，模块本身没有 deploy。

## 数据与隐私

- 上传文件、复现包、导出报告只落 `out/`（由 `tools/certify.py` 与 `run_episode` 生成，不随公开 clone 分发；见 `.gitignore` 的 `out/`、`out/packs/` 条目）；下载路由只允许 `games/`、`out/packs/` 与 `out/exports/`，其余工作目录文件仍拒绝下载。
- 凭据只从平台环境变量读取，不打印、不落盘、不写进报告。
- 公开创空间是否已部署当前候选，以匿名复验的 HEAD/tree 与页面哈希为准，不以本地认证代替。
