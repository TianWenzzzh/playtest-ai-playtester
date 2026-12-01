# 对话化 + 实时过程流 Implementation Plan

**Goal:** 把 PlayTest 的主交互改为对话框，AI 试玩分析期间用真实后端事件驱动对话流，辅助功能收进侧栏。

**Architecture:** 保留 `do_scan`/`do_analyze`/`do_analyze_upload`/`do_replay`/`do_fix` 的计算逻辑；`run_episode` 与上传 worker 暴露真实进度事件；`ui.py` 用后台线程和队列驱动 `gr.Chatbot(type="messages")`，主生成器实时 yield，10 秒无事件时发 heartbeat。分析任务使用全局锁避免 2 vCPU 上多个 Chromium/LLM 争抢；按 session 保存 canonical history，延迟 listener 获锁后先合并 canonical history。取消信号贯穿试玩、上传、诊断和 LLM 调用。

**Tech Stack:** Python 3.13、Gradio 6.31、Playwright、`tools/certify.py` full 18 步（含两份 m13）。

**Spec:** `D:/AI游戏比赛/raw/sprint-1126/chat-streaming-design.md`（仓外，不参与候选摘要）。

## Global Constraints

- 不 commit / push / deploy / publish / 正式提交；登录、发帖、提交由用户本人操作。
- 不打印、复制、落盘任何凭据值。
- 不为凑绿放宽判据；失败留档并标「被取代」。
- 认证期间对候选树零写入；认证日志与 rc 一律写仓外。
- 现有按钮角色名/文案保留：`① 开始试玩`、`② 一键复现`、`③ 自动修复`、`🔍 AI 试玩分析`、`📤 上传并分析`。
- `run_episode` 未传 `progress` 时行为不变。

---

### Task 1: `run_episode` 增加真实进度与取消回调

- [x] 写失败测试并确认 RED。
- [x] 增加 `progress`/`cancelled`，发 `browser_started`、`step`、`probe`、`defect`、`episode_done`。
- [x] 最后一步取消不得伪装成功；调用前取消不得启动浏览器。
- [x] `tests/m13_progress.py` GREEN。

### Task 2: 上传路径透出阶段与真实结果

- [x] 写失败测试并确认 RED。
- [x] `run_upload_trial` 发 `stage`/`trial_started`/`trial_done`。
- [x] `trial_done` 带 `steps`、`distinct_states`、`reached_win`，聊天显示真实结局。
- [x] 取消贯穿上传 worker；异常与降级不伪装成功。
- [x] `tests/m13_progress.py` GREEN。

### Task 3: 侧栏 + Chatbot + 底部输入 + 生成器

- [x] 写失败测试并确认 RED。
- [x] `stream_action(kind, game, file, url, history, state, session_key=None)` 供 analyze/upload/发送共用。
- [x] scan/replay/fix 保留开发者侧栏；iframe 与复现包不进入气泡。
- [x] Chatbot 禁止 raw HTML；首次发送清空输入，后续进度 yield 使用 `gr.skip()` 保留草稿。
- [x] 同会话重复触发向唯一活动队列发 busy；跨会话忙时返回可见消息且不启动第二个分析。
- [x] canonical history 防延迟 listener 用旧快照覆盖最终报告。
- [x] waiter/worker `Thread.start` 失败均不泄漏任务锁；断连取消后台分析。
- [x] `tests/m13_ui_stream.py` GREEN。

### Task 4: LLM 取消与真实用量

- [x] 写失败测试并确认 RED。
- [x] 调用前取消零请求；调用中取消立即返回，迟到内容不回写报告。
- [x] 在途请求无法撤回时，迟到 usage 与真实耗时仍补记，并单列 `cancelled_inflight`。
- [x] 请求槽释放前不叠加下一次请求；普通失败不重复计数。
- [x] `tests/m8_llm_client.py` GREEN。

### Task 5: release_ui 验证真实流式

- [x] 报告作用域限定 `[role="log"][aria-label="chatbot conversation"]`。
- [x] 单次 DOM 快照同时返回 text/reports，消除截止边界交叉读取。
- [x] 同一 bot-row 重复标题只计一轮；Chatbot 外静态标题不计入。
- [x] 上传 e2e 必须到达胜利结局，不只检查报告标题。
- [x] 草稿检查先证明第二轮仍在活动流，且后续进度不清空草稿。
- [x] 最新 Windows release_ui 全绿并逐张目视截图（36/36，12 张）。
- [ ] 最新 Linux profile 臂全绿；默认 seccomp 臂保留 RC=1 与 `no usable sandbox` 根因。

### Task 6: 冻结、全链、包与文档

- [ ] 所有改动收口后冻结全树，仓外运行 `tools/certify.py full`。
- [ ] clean-room quickstart 5/5。
- [ ] 重算 source digest、tar、tracked patch、manifest、untracked 清单；干净基线复放并逐字节对账。
- [ ] 更新提交清单、工时台账、`candidate-release-evidence.json`，保留被取代运行。
- [ ] 只读复验目标创空间当前字节；候选未部署。

## Review Fixes

- 延迟 listener 旧快照覆盖、跨会话静默：已 TDD 修复。
- 在途取消少算 token/耗时：已 TDD 修复。
- 全文 substring 冒充报告轮数、上传无身份校验、草稿检查未证明活动流：已用真实 DOM、胜利结果与活动流检查闭合。
