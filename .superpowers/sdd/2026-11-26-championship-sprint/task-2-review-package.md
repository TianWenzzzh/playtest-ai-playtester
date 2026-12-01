# Task 2 review package

BASE=157941ec35d525adea1d2d53ce5e4485492567e2
Pre-task tracked state reconstructed from HEAD plus the accepted Task 1 patch.

## playtest/agent.py
before_sha256=d6b6512b4d5255a947c172318cc5ba3378ee954ebc4dbf3e309b3e95ea46a451
after_sha256=60ae7c8c84d7b109c98bccb937443833512c3e764568eaeb837f10984a06f2f8
```diff
--- a/playtest/agent.py
+++ b/playtest/agent.py
@@ -2,21 +2,21 @@
 
 架构上有一条不能让步的规矩：**探测会改变世界的，不许在录制轨迹的同时做**。
 可达性探测要穷举动作、要推进虚拟时钟，如果它在录制循环里跑，
 录下来的"动作序列"就不再等于重放时要执行的动作序列 —— 复现包当场作废，
 而且是那种"本地全绿、评委一跑就红"的作废。
 所以这里分成两步：先纯录制，再另开一个实例做诊断。
 """
 from __future__ import annotations
 
 import time
-from dataclasses import dataclass
+from dataclasses import dataclass, field
 from pathlib import Path
 from typing import Any, Callable
 
 from . import detectors
 from .env import BrowserEnv, Snapshot
 from .policies import (CluePolicy, CuriosityPolicy, LLMMemoryPolicy, LLMPolicy,
                        OraclePolicy, RandomPolicy, SemanticPolicy, SweepPolicy)
 from .trace import TraceRecorder, replay, save_pack
 
 __all__ = [
@@ -48,47 +48,50 @@
     reached_win: bool
     defect: dict[str, Any] | None = None
     pack: dict[str, Any] | None = None
     verification: dict[str, Any] | None = None
     wall_ms: int = 0
     error: str | None = None
     probes: int = 0
     policy_trace: dict[str, Any] = None  # type: ignore[assignment]
     # 渲染后端报警（软件渲染时非空）。不参与任何哈希，只影响证据强度的表述。
     render_note: str = ""
+    action_trace: list[dict[str, Any]] = field(default_factory=list)
 
 
 def _trace(policy: Any) -> dict[str, Any]:
     trace = getattr(policy, "trace", None)
     if not callable(trace):
         return {}
     try:
         return dict(trace() or {})
     except Exception as exc:  # noqa: BLE001 - 策略自述失败不该拖垮整局
         return {"trace_error": f"{type(exc).__name__}: {exc}"}
 
 
 def diagnose(
     game_url: str,
     seed: int,
     prefix: list[str],
     horizon: int = 12,
     headless: bool = True,
     offline: Any = None,
     har_path: str | None = None,
+    sandboxed: bool = False,
 ) -> dict[str, Any] | None:
     """新开一个实例，重放到 prefix 末端，再做可达性探测。
 
     单独开实例不是为了省事，是因为探测本身要消耗帧数并回滚状态 ——
     留在录制实例里就会污染那条要被复现的轨迹。
     """
-    env = BrowserEnv(game_url, headless=headless, offline=offline, har_path=har_path)
+    env = BrowserEnv(game_url, headless=headless, offline=offline, har_path=har_path,
+                     sandboxed=sandboxed)
     try:
         env.start()
         env.reset(seed)
         for a in prefix:
             env.step(a)
         snap = env.read()
         if snap.over:
             return None
         return detectors.probe_deadend(env, snap, horizon=horizon)
     finally:
@@ -100,23 +103,25 @@
     seed: int,
     policy: Policy,
     max_steps: int = 120,
     stagnation_trigger: int = 4,
     probe_every: int = 5,
     horizon: int = 12,
     headless: bool = True,
     extra_defect_check: Callable[[Snapshot], dict[str, Any] | None] | None = None,
     offline: Any = None,
     har_path: str | None = None,
+    sandboxed: bool = False,
 ) -> EpisodeResult:
     t0 = time.time()
-    env = BrowserEnv(game_url, headless=headless, offline=offline, har_path=har_path)
+    env = BrowserEnv(game_url, headless=headless, offline=offline, har_path=har_path,
+                     sandboxed=sandboxed)
     recorder: TraceRecorder | None = None
     try:
         env.start()
         render_note = env.render_note
         recorder = TraceRecorder(env, seed)
         seen: set[str] = {recorder.start.hash}
         history: list[str] = []
         snap = recorder.start
         prev_errors = 0
         stale = 0
@@ -150,54 +155,54 @@
                 seen.add(snap.hash)
                 stale = 0
                 novel_since_probe += 1
 
             should_probe = (stale >= stagnation_trigger) or (novel_since_probe >= probe_every)
             if not defect and should_probe and not snap.over:
                 probes += 1
                 novel_since_probe = 0
                 stale = 0
                 defect = diagnose(game_url, seed, list(history), horizon=horizon,
-                                  headless=headless, offline=offline)
+                                  headless=headless, offline=offline, sandboxed=sandboxed)
 
             if defect:
                 defect["found_by_step"] = step_i
                 defect["detail"] = {**defect.get("detail", {}), "witness_prefix": list(history)}
                 if hasattr(policy, "note_dead_end"):
                     policy.note_dead_end(snap.hash, defect["kind"])
                 result = EpisodeResult(
                     seed=seed, policy=policy.name, steps=len(recorder.actions), frames=snap.frame,
                     distinct_states=len(seen), reached_over=snap.over, reached_win=snap.win,
-                    defect=defect, probes=probes, policy_trace=_trace(policy),
-                    render_note=render_note,
+                    defect=defect, action_trace=list(recorder.actions), probes=probes,
+                    policy_trace=_trace(policy), render_note=render_note,
                 )
                 result.pack = recorder.record_defect(defect)
                 result.wall_ms = int((time.time() - t0) * 1000)
                 return result
 
         result = EpisodeResult(
             seed=seed, policy=policy.name, steps=len(recorder.actions), frames=snap.frame,
             distinct_states=len(seen), reached_over=snap.over, reached_win=snap.win,
-            defect=None, probes=probes, policy_trace=_trace(policy),
-            render_note=render_note,
+            defect=None, action_trace=list(recorder.actions), probes=probes,
+            policy_trace=_trace(policy), render_note=render_note,
         )
         # 🔴 尸检：局以"输"结束不等于局面本来可赢。
         # 实测漏报就是这么来的 —— blocky-jump 第 5 层间隙超限，角色连摔三次致死，
         # episode 因为 over 提前结束，可达性探测一次都没跑，缺陷被判成"没有缺陷"。
         # 死亡会把不可通关掩盖掉，而"会死"和"赢不了"是两件必须分开说的事。
         if snap.over and not snap.win and recorder.actions:
             probes += 1
             result.probes = probes
             prefix = [a["action"] for a in recorder.actions][:-1]
             if prefix:
                 post = diagnose(game_url, seed, prefix, horizon=horizon,
-                                headless=headless, offline=offline)
+                                headless=headless, offline=offline, sandboxed=sandboxed)
                 if post:
                     post["found_by_step"] = len(prefix)
                     post["detail"] = {**post.get("detail", {}),
                                       "witness_prefix": list(prefix),
                                       "post_mortem": True,
                                       "note": post["detail"].get("note", "") +
                                               "（本局以失败告终，尸检确认此前已无赢的路径）"}
                     result.defect = post
                     result.pack = recorder.record_defect(post)
         result.wall_ms = int((time.time() - t0) * 1000)
```

## tests/m0_smoke.py
before_sha256=f030ed07faafbb6f510014cc46e7253427fc132bd8e80e4d2ea266d010f64ace
after_sha256=f4cba8a46eec14d26bc2cd4d62a6512f67b3cb239415d0808bc3e85a071e915e
```diff
--- a/tests/m0_smoke.py
+++ b/tests/m0_smoke.py
@@ -91,20 +91,24 @@
     env.reset(SEED)
     r2 = env.read()
     check("同种子 → 同平台布局", r1.data["level"] == r2.data["level"] and r1.hash == r2.hash)
     env.reset(SEED + 7)
     r3 = env.read()
     check("换种子 → 不同关卡布局", r3.hash != r1.hash)
 
 print("== 5. 探索器开火 + 复现包回放校验 ==")
 res = run_episode(GAME, SEED, CuriosityPolicy(SEED), max_steps=40)
 check("探索器发现缺陷", res.defect is not None, res.error or f"probes={res.probes}")
+if res.pack:
+    check("EpisodeResult 暴露原始动作轨迹",
+          res.action_trace == res.pack["actions"],
+          f"trace={len(res.action_trace)} pack={len(res.pack['actions'])}")
 if res.defect:
     print("     缺陷类型:", res.defect["kind"])
     print("     签名:", res.defect["signature"])
     print("     证据:", json.dumps(res.defect.get("detail", {}).get("state"), ensure_ascii=False))
     v = verify_pack(GAME, res.pack)
     print("     回放校验:", json.dumps(v, ensure_ascii=False))
     check("复现包在新实例里逐帧哈希全等", v["replayed"] is True, f"{v.get('steps_matched')}/{v.get('steps_total')}")
     res.pack["verification"] = v
     OUT.mkdir(exist_ok=True)
     p = save_pack(res.pack, OUT / f"m0-{pack_id(res.pack)}.json")
```

## task-2-red.log
```text
== 1. 探针注入与模式 ==
  PASS  probe 模式 = registered  [registered]
  PASS  动作空间非空  [jump,wait]
  PASS  同种子 reset 得到同初始状态  [sha256:45ee77529c8ace09b]
  PASS  换种子得到不同初始状态
== 2. 确定性：同 (seed, 动作序列) 两次独立进程逐帧哈希全等 ==
  PASS  两次独立浏览器实例的哈希序列逐值相等  [11 帧]
     45ee77 7647aa 3f629e 3f629e fa6106 7c1e50 7c1e50 7c1e50 7c1e50 7c1e50 7c1e50
== 3. 虚拟时钟真的在控制时间（不是墙钟） ==
  PASS  不推进时时钟不动  [10]
  PASS  时钟 advance(30) 恰好 +30 帧  [10->40]
  PASS  env 推进规则可复现且不小于请求帧数  [[34, 34]]
== 4. 种子真的在控制随机 ==
  PASS  同种子 → 同平台布局
  PASS  换种子 → 不同关卡布局
== 5. 探索器开火 + 复现包回放校验 ==
  PASS  探索器发现缺陷  [probes=1]
Traceback (most recent call last):
  File "D:\AI游戏比赛\repo-upload-safety\tests\m0_smoke.py", line 103, in <module>
    res.action_trace == res.pack["actions"],
    ^^^^^^^^^^^^^^^^
AttributeError: 'EpisodeResult' object has no attribute 'action_trace'
RC=1
```

## task-2-green-m0.log
```text
== 1. 探针注入与模式 ==
  PASS  probe 模式 = registered  [registered]
  PASS  动作空间非空  [jump,wait]
  PASS  同种子 reset 得到同初始状态  [sha256:45ee77529c8ace09b]
  PASS  换种子得到不同初始状态
== 2. 确定性：同 (seed, 动作序列) 两次独立进程逐帧哈希全等 ==
  PASS  两次独立浏览器实例的哈希序列逐值相等  [11 帧]
     45ee77 7647aa 3f629e 3f629e fa6106 7c1e50 7c1e50 7c1e50 7c1e50 7c1e50 7c1e50
== 3. 虚拟时钟真的在控制时间（不是墙钟） ==
  PASS  不推进时时钟不动  [10]
  PASS  时钟 advance(30) 恰好 +30 帧  [10->40]
  PASS  env 推进规则可复现且不小于请求帧数  [[34, 34]]
== 4. 种子真的在控制随机 ==
  PASS  同种子 → 同平台布局
  PASS  换种子 → 不同关卡布局
== 5. 探索器开火 + 复现包回放校验 ==
  PASS  探索器发现缺陷  [probes=1]
  PASS  EpisodeResult 暴露原始动作轨迹  [trace=8 pack=8]
     缺陷类型: unwinnable
     签名: unwinnable@fa610641321a|terminals=2|horizon=12
     证据: {"cooldown": 0, "dead": false, "hp": 1, "level": 1, "maxGap": 6, "nextGap": 4, "reach": 3, "score": 13, "total": 11, "won": false}
     回放校验: {"replayed": true, "initial_hash_matched": true, "steps_matched": 8, "steps_total": 8, "hashes_match": true, "mismatch": null, "timed_out": false, "timeout_seconds": 120, "storage_injected": false, "determinism_class": {"level": "bit_reproducible", "claim": "同一 (初始状态, 种子, 动作序列) 在新实例里逐帧哈希全等"}}
  PASS  复现包在新实例里逐帧哈希全等  [8/8]
     落盘: D:\AI游戏比赛\repo-upload-safety\out\m0-cee30306021d9582.json
== 5b. 包身份：pack_id 必须绑住输入，且两次独立录制给出同一枚 ==
  PASS  同一 (url, seed, 策略) 两次独立录制 → pack_id 逐字相同  [cee30306021d9582 vs cee30306021d9582 · steps=8/8]
  PASS  改 url → pack_id 必须变  [cee30306021d9582 vs a04b94093f9cad47]
  PASS  改 seed → pack_id 必须变  [cee30306021d9582 vs 2bf2799646d37226]
  PASS  改 动作序列 → pack_id 必须变  [cee30306021d9582 vs 43707946f9c530d6]
  PASS  改 缺陷签名 → pack_id 必须变  [cee30306021d9582 vs e0f42f11993e760b]
  PASS  改录制时间戳 → pack_id 不变（身份不随墙钟漂移）  [cee30306021d9582]
== 6. 正对照：把间隙上限收到可跳距离以内，工具必须保持沉默 ==
  PASS  可通关变体上零误报  [0/5 误报]
== 7. 随机策略基线（对照表里的下限） ==
  PASS  随机基线能跑完  [steps=5 states=5 defect=unwinnable]
== 8. 策略层：语义启发式 + LLM 不可用时必须如实标注降级 ==
  PASS  语义策略能跑完  [steps=4 defect=unwinnable]
  PASS  LLM 策略在无端点时不崩
  PASS  LLM 不可用被如实记进 trace  [LLM 全程不可用，本列实际等价于 curiosity]
  PASS  LLM 臂仍产出可用结果（等价 curiosity）
     降级原因: 缺少配置: base_url,api_key
== 8b. LLM 记账：整局计数与三态降级由数出来的字段说话 ==
  PASS  合法命中：degradation=none、hits 与 decision_count 等于整局步数、零回退  [{"degradation": "none", "llm_hits": 5, "llm_misses": 0, "fallbacks": 0, "decision_count": 5}]
  PASS  非法动作：degradation=invalid_action、misses 与回退都计满、非法动作没被执行  [{"degradation": "invalid_action", "llm_hits": 0, "llm_misses": 4, "fallbacks": 4, "decision_count": 4}]
  PASS  端点不在：degradation=endpoint_unavailable、零调用、整局都算回退  [{"degradation": "endpoint_unavailable", "llm_hits": 0, "llm_misses": 0, "fallbacks": 3, "decision_count": 3, "calls": {"calls": 0, "failures": 0}}]
  PASS  预算用完：前 2 步算命中、后 3 步计入 cap_skipped、降级为 decision_cap  [{"degradation": "decision_cap", "llm_hits": 2, "llm_misses": 0, "fallbacks": 3, "decision_count": 5, "cap_skipped": 3}]
== 9. 渲染后端自证：软件渲染必须报警，且仪器不许改动被测游戏 ==
  PASS  探针报得出渲染后端  [{"webgl": true, "renderer": "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)), SwiftShader driver)", "vendor": "Google Inc. (Go]
  PASS  环境量已归集成报警句
  PASS  本机是软件渲染 ⇒ 必须正在报警  [🔴 软件渲染（`ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)),]
  PASS  重复读渲染后端不改变状态哈希  [sha256:99e42 vs sha256:99e42 · renderer=ANGLE (Google, Vulkan 1.3.0 (SwiftShader]
  PASS  渲染后端读数跨调用一致（环境量该有的样子）
  PASS  植入 SwiftShader ⇒ 分类器开火  [🔴 软件渲染（`ANGLE (Google, Vulkan 0.0.0 (SwiftShader, llvmpipe)`]
  PASS  真 GPU ⇒ 分类器沉默
  PASS  掩码串 ⇒ 降档而不是沉默  [⚠️ 只拿到掩码后的 renderer 串 ⇒ 是否软件渲染判不准，强度降一档]
  PASS  空读数不许编出一句报警

M0 全部通过
RC=0
```

## task-2-green-m2.log
```text
== 0. 先拿到一个真实开火的复现包 ==
  PASS  基线开火
      unwinnable unwinnable@fa610641321a|terminals=2|horizon=12
== 1. 锚点纪律：0 次与 2 次都必须炸 ==
  PASS  源文件被复制而非原地改  [['index.html']]
  PASS  锚点 0 次 被拒  [锚点出现 0 次，要求恰好 1 次：index.html :: '这一行在本文件里不存在']
  PASS  锚点 2 次 被拒  [锚点出现 3 次，要求恰好 1 次：index.html :: 'G.platforms[G.idx + 1]']
  PASS  空操作 被拒  [补丁是空操作（old == new），这类'修复'永远不会改变判据]
== 2. 真补丁：缺陷消失 ==
  PASS  修复闭环 ok  [缺陷判据不再开火; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
     回归: {"seeds": 5, "defects": {}, "errors": 0}
  PASS  其余种子无新缺陷  [{}]
  PASS  报告里标明补丁来自人工
== 3. 负控：改无关行时缺陷必须还在 ==
  PASS  无关改动没有把它判绿  [缺陷仍存在：unwinnable; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
  PASS  负控后缺陷仍在原位  [{'kind': 'unwinnable', 'first_seen_step': 88, 'signature': 'unwinnable@fa610641321a|terminals=2|horizon=12', 'detail': {'state': {'cooldown': 0, 'dead': False, 'hp': 1, 'level': 1, 'maxGap': 6, 'nextGap': 4, 'reach': 3, 'score': 13, 'total': 11, 'won': False}, 'horizon': 12, 'terminals_reachable': [{'hash': 'sha256:7c1e50031f9df3fd9c31b4baa868bde16b3c4bc2505b9baee62b1d6065e8068d', 'win': False, 'depth': 1, 'action': 'jump'}, {'hash': 'sha256:7c1e50031f9df3fd9c31b4baa868bde16b3c4bc2505b9baee62b1d6065e8068d', 'win': False, 'depth': 2, 'action': 'jump'}], 'note': '可达终局全部为失败结局：该局面已不可能通关'}}]
== 4. LLM 生成器在无端点时如实返回 None，不编造补丁 ==
  PASS  无端点时不产出补丁  [缺少配置: base_url,api_key]
== 5. 「修好了」这个词的三条腿：回归必须进布尔值，不能只进备注 ==
  PASS  植入回归 ⇒ 判红（旧代码这里会判绿）  [["引入回归：其余种子出现新缺陷 {'crash': 2}"]]
  PASS  判红要说清是哪条腿  [["引入回归：其余种子出现新缺陷 {'crash': 2}"]]
  PASS  其余种子跑炸也不算修好  [["其余种子有 3 局跑炸 —— 崩溃不是'修好了'的一部分"]]
  PASS  缺陷仍在原位 ⇒ 判红
  PASS  三条腿都过 ⇒ 判绿（正向对照，防我把判据写死成恒红）  [['缺陷判据不再开火']]
  PASS  真夹具那一次仍然判绿（说明新布尔没被写死成恒红）  [缺陷判据不再开火; 补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力]
  PASS  真夹具的回归读数干净  [{"seeds": 5, "defects": {}, "errors": 0}]
== 6. 复现包 ingestion 结构校验：坏包干净拒绝，真实合法包仍接受 ==
  PASS  缺 game 键被干净拒绝  [缺 game 对象（或类型错）]
  PASS  缺 initial_state.seed 被干净拒绝  [缺 initial_state.seed（整数）]
  PASS  缺 initial_state.hash 被干净拒绝  [缺 initial_state.hash（非空字符串）]
  PASS  缺 actions 被干净拒绝  [缺 actions（非空动作序列）]
  PASS  缺 defect.signature 被干净拒绝  [缺 defect.signature（非空字符串）]
  PASS  game 类型错（非 dict）被干净拒绝  [缺 game 对象（或类型错）]
  PASS  actions 类型错（非 list）被干净拒绝  [缺 actions（非空动作序列）]
  PASS  空 actions 被干净拒绝  [缺 actions（非空动作序列）]
  PASS  seed 类型错（非 int）被干净拒绝  [缺 initial_state.seed（整数）]
  PASS  action 项缺 hash_after 被干净拒绝  [actions[0].hash_after 必须是字符串]
  PASS  真实合法包仍被接受（正对照，防恒红把合法包也拒了）
== 6b. UI ingestion（do_replay/do_fix）同样干净拒绝，不在坏包上开浏览器 ==
  PASS  do_replay 缺 game 干净拒绝（不 KeyError 崩）  [复现包结构不完整：`缺 game 对象（或类型错）`]
  PASS  do_fix 缺 game 干净拒绝（不裸崩）  [复现包结构不完整：`缺 game 对象（或类型错）`]
== 6c. replay_repeat ingestion 同样干净拒绝坏包（堵 tools/replay_repeat.py:97 裸 json.loads 旁路） ==
输入快照 dummy.har：15 B / sha256=0ef36482f5ea57d9…
  PASS  replay_repeat 坏包干净拒绝（不 KeyError 裸崩）  [缺 initial_state 对象（或类型错）]
输入快照 dummy.har：15 B / sha256=0ef36482f5ea57d9…
  cee30306021d9582 第 1 遍 rc=0 1/1 hashes_match=True

已写 D:\AI游戏比赛\repo-upload-safety\out\fix-work\schema\replay_repeat\repeat.json：1 枚包 × 1 遍；不一致 0 枚
  PASS  replay_repeat 好包仍被接受（正对照，防恒红）  [rc=0]

M2 修复闭环全部通过
RC=0
```

