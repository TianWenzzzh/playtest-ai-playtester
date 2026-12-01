"""探索主体：策略 + 主循环 + 缺陷落盘与回放校验。

架构上有一条不能让步的规矩：**探测会改变世界的，不许在录制轨迹的同时做**。
可达性探测要穷举动作、要推进虚拟时钟，如果它在录制循环里跑，
录下来的"动作序列"就不再等于重放时要执行的动作序列 —— 复现包当场作废，
而且是那种"本地全绿、评委一跑就红"的作废。
所以这里分成两步：先纯录制，再另开一个实例做诊断。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import detectors
from .env import BrowserEnv, Snapshot
from .policies import (CluePolicy, CuriosityPolicy, LLMMemoryPolicy, LLMPolicy,
                       OraclePolicy, RandomPolicy, SemanticPolicy, SweepPolicy)
from .trace import TraceRecorder, replay, save_pack

__all__ = [
    "CluePolicy", "CuriosityPolicy", "LLMMemoryPolicy", "LLMPolicy", "OraclePolicy",
    "RandomPolicy", "SemanticPolicy", "SweepPolicy",
    "EpisodeResult", "run_episode", "diagnose", "diagnose_outcome", "verify_pack", "sweep", "POLICIES",
    "run_seed_episode", "episode_snapshot", "episode_from_snapshot",
]

_EPISODE_FIELDS = (
    "seed", "policy", "steps", "frames", "distinct_states", "reached_over", "reached_win",
    "defect", "pack", "verification", "wall_ms", "error", "probes", "policy_trace",
    "render_note", "action_trace", "resources_blocked", "error_kind",
)

POLICIES: dict[str, type] = {
    "random": RandomPolicy,
    "curiosity": CuriosityPolicy,
    "semantic": SemanticPolicy,
    "clue": CluePolicy,
    "oracle": OraclePolicy,
    "sweep": SweepPolicy,
    "llm": LLMPolicy,
    "llm_memory": LLMMemoryPolicy,
}


@dataclass
class EpisodeResult:
    seed: int
    policy: str
    steps: int
    frames: int
    distinct_states: int
    reached_over: bool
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
    action_trace: list[dict[str, Any]] = field(default_factory=list)


def episode_snapshot(episode: Any) -> dict[str, Any]:
    """把一局试玩压成可 JSON 落盘的快照，供跨进程续跑。

    快照里只保留分析需要的字段；不可序列化的值降级为字符串，
    绝不因此把整局变成「不可判定」。
    """
    data = {}
    for name in _EPISODE_FIELDS:
        value = getattr(episode, name, None)
        if value is None and name == "policy_trace":
            value = {}
        data[name] = value
    return json.loads(json.dumps(data, ensure_ascii=False, default=str))


def episode_from_snapshot(snapshot: dict[str, Any]) -> Any:
    """把快照还原成一个带属性的对象 —— 分析侧只用 getattr 读它。"""
    from types import SimpleNamespace

    return SimpleNamespace(**dict(snapshot or {}))


def _trace(policy: Any) -> dict[str, Any]:
    trace = getattr(policy, "trace", None)
    if not callable(trace):
        return {}
    try:
        return dict(trace() or {})
    except Exception as exc:  # noqa: BLE001 - 策略自述失败不该拖垮整局
        return {"trace_error": f"{type(exc).__name__}: {exc}"}


def diagnose_outcome(
    game_url: str,
    seed: int,
    prefix: list[str],
    horizon: int = 12,
    headless: bool = True,
    offline: Any = None,
    har_path: str | None = None,
    sandboxed: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """新开一个实例，重放到 prefix 末端，再返回 defect/clear/inconclusive。"""
    if cancelled is not None and cancelled():
        return {"status": "inconclusive", "reason": "cancelled", "defect": None}
    env = BrowserEnv(game_url, headless=headless, offline=offline, har_path=har_path,
                     sandboxed=sandboxed)
    try:
        env.start()
        env.reset(seed)
        for a in prefix:
            if cancelled is not None and cancelled():
                return {"status": "inconclusive", "reason": "cancelled", "defect": None}
            env.step(a)
        snap = env.read()
        defect = detectors.check_step(env, snap, 0)
        if defect:
            return {"status": "defect", "reason": defect["kind"], "defect": defect}
        if snap.over:
            if snap.win:
                return {"status": "clear", "reason": "terminal_win", "defect": None}
            return {"status": "inconclusive", "reason": "terminal", "defect": None}
        if cancelled is not None and cancelled():
            return {"status": "inconclusive", "reason": "cancelled", "defect": None}
        return detectors.probe_deadend_outcome(env, snap, horizon=horizon, cancelled=cancelled)
    finally:
        env.close()


def diagnose(
    game_url: str,
    seed: int,
    prefix: list[str],
    horizon: int = 12,
    headless: bool = True,
    offline: Any = None,
    har_path: str | None = None,
    sandboxed: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any] | None:
    """兼容探索循环的 defect-or-None 视图；不可判定时保持沉默。"""
    outcome = diagnose_outcome(game_url, seed, prefix, horizon=horizon, headless=headless,
                               offline=offline, har_path=har_path, sandboxed=sandboxed,
                               cancelled=cancelled)
    return outcome["defect"] if outcome["status"] == "defect" else None


def run_episode(
    game_url: str,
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
    sandboxed: bool = False,
    progress: Callable[[dict], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    frame_dir: Path | None = None,
) -> EpisodeResult:
    t0 = time.time()

    def emit(event: dict) -> None:
        if progress is not None:
            progress(event)

    def capture_frame(tag: str) -> str | None:
        """缺陷发现时落一张真实截图（仅 UI 传入 frame_dir 时启用）。"""
        if frame_dir is None:
            return None
        try:
            frame_dir.mkdir(parents=True, exist_ok=True)
            path = frame_dir / f"{tag}.png"
            env.page.screenshot(path=str(path))
            return str(path)
        except Exception:  # noqa: BLE001 - 截图失败不应拖垮缺陷判定
            return None

    def is_cancelled() -> bool:
        return cancelled is not None and cancelled()

    if is_cancelled():
        result = EpisodeResult(seed=seed, policy=policy.name, steps=0, frames=0,
                               distinct_states=0, reached_over=False, reached_win=False,
                               error="cancelled", wall_ms=int((time.time() - t0) * 1000))
        emit({"type": "episode_done", "steps": 0, "distinct_states": 0,
              "wall_ms": result.wall_ms, "horizon": horizon, "error": result.error})
        return result
    env = BrowserEnv(game_url, headless=headless, offline=offline, har_path=har_path,
                     sandboxed=sandboxed)
    recorder: TraceRecorder | None = None
    try:
        env.start()
        render_note = env.render_note
        emit({"type": "browser_started", "render_note": render_note})
        recorder = TraceRecorder(env, seed)
        seen: set[str] = {recorder.start.hash}
        history: list[str] = []
        snap = recorder.start
        prev_errors = 0
        stale = 0
        novel_since_probe = 0
        probes = 0

        def cancelled_result() -> EpisodeResult:
            result = EpisodeResult(
                seed=seed, policy=policy.name, steps=len(recorder.actions), frames=snap.frame,
                distinct_states=len(seen), reached_over=snap.over, reached_win=snap.win,
                error="cancelled", wall_ms=int((time.time() - t0) * 1000),
            )
            emit({"type": "episode_done", "steps": result.steps,
                  "distinct_states": result.distinct_states, "wall_ms": result.wall_ms, "horizon": horizon,
                  "error": result.error})
            return result

        # 本局里"曾经起过作用"的动作集合。ui_dead_end 要靠它把
        # "这次没变化"升级成"从来没变化"，否则状态相关的合法空操作会被误报。
        ever_effective: set[str] = set()

        for step_i in range(max_steps):
            if is_cancelled():
                return cancelled_result()
            if snap.over:
                break

            action = policy.choose(env.actions(), snap, seen, history)
            before = snap
            snap = recorder.step(action)
            emit({
                "type": "step", "step": step_i + 1, "action": action,
                "hash": snap.hash, "new": snap.hash != before.hash,
                "over": snap.over, "win": snap.win,
            })
            history.append(action)
            if snap.hash != before.hash:
                ever_effective.add(action)

            defect = detectors.check_step(env, snap, prev_errors)
            if not defect:
                defect = detectors.check_ui_dead_end(env, action, before, snap, ever_effective)
            if not defect and extra_defect_check:
                defect = extra_defect_check(snap)
            prev_errors = snap.errors
            if is_cancelled():
                return cancelled_result()

            if snap.hash in seen:
                stale += 1
            else:
                seen.add(snap.hash)
                stale = 0
                novel_since_probe += 1

            should_probe = (stale >= stagnation_trigger) or (novel_since_probe >= probe_every)
            if not defect and should_probe and not snap.over:
                probes += 1
                novel_since_probe = 0
                stale = 0
                emit({"type": "probe", "step": step_i + 1})
                defect = diagnose(game_url, seed, list(history), horizon=horizon,
                                  headless=headless, offline=offline, sandboxed=sandboxed,
                                  cancelled=cancelled)
                if is_cancelled():
                    return cancelled_result()

            if defect:
                defect["found_by_step"] = step_i
                defect["detail"] = {**defect.get("detail", {}), "witness_prefix": list(history)}
                frame = capture_frame(f"{seed}-{step_i + 1}-{defect['kind']}-{int(time.time() * 1000)}")
                emit({"type": "defect", "kind": defect["kind"], "step": step_i + 1,
                      "signature": defect.get("signature"),
                      "witness": defect["detail"].get("witness_prefix"),
                      "frame": frame})
                if hasattr(policy, "note_dead_end"):
                    policy.note_dead_end(snap.hash, defect["kind"])
                result = EpisodeResult(
                    seed=seed, policy=policy.name, steps=len(recorder.actions), frames=snap.frame,
                    distinct_states=len(seen), reached_over=snap.over, reached_win=snap.win,
                    defect=defect, action_trace=list(recorder.actions), probes=probes,
                    policy_trace=_trace(policy), render_note=render_note,
                )
                result.pack = recorder.record_defect(defect)
                result.wall_ms = int((time.time() - t0) * 1000)
                emit({"type": "episode_done", "steps": result.steps,
                      "distinct_states": result.distinct_states, "wall_ms": result.wall_ms, "horizon": horizon,
                      "error": result.error})
                return result

        if is_cancelled():
            return cancelled_result()
        result = EpisodeResult(
            seed=seed, policy=policy.name, steps=len(recorder.actions), frames=snap.frame,
            distinct_states=len(seen), reached_over=snap.over, reached_win=snap.win,
            defect=None, action_trace=list(recorder.actions), probes=probes,
            policy_trace=_trace(policy), render_note=render_note,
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
                                headless=headless, offline=offline, sandboxed=sandboxed,
                                cancelled=cancelled)
                if is_cancelled():
                    return cancelled_result()
                if post:
                    post["found_by_step"] = len(prefix)
                    post["detail"] = {**post.get("detail", {}),
                                      "witness_prefix": list(prefix),
                                      "post_mortem": True,
                                      "note": post["detail"].get("note", "") +
                                              "（本局以失败告终，尸检确认此前已无赢的路径）"}
                    result.defect = post
                    result.pack = recorder.record_defect(post)
                    frame = capture_frame(f"{seed}-pm-{post['kind']}-{int(time.time() * 1000)}")
                    emit({"type": "defect", "kind": post["kind"],
                          "step": post["found_by_step"] + 1,
                          "signature": post.get("signature"),
                          "witness": post["detail"].get("witness_prefix"),
                          "frame": frame})
        if is_cancelled():
            return cancelled_result()
        result.wall_ms = int((time.time() - t0) * 1000)
        emit({"type": "episode_done", "steps": result.steps,
              "distinct_states": result.distinct_states, "wall_ms": result.wall_ms, "horizon": horizon,
              "error": result.error})
        return result
    except Exception as exc:  # noqa: BLE001 - 探索器不能因为一个游戏炸掉整批评测
        result = EpisodeResult(
            seed=seed, policy=policy.name, steps=0, frames=0, distinct_states=0,
            reached_over=False, reached_win=False,
            error=f"{type(exc).__name__}: {exc}", wall_ms=int((time.time() - t0) * 1000),
        )
        emit({"type": "episode_done", "steps": 0, "distinct_states": 0,
              "wall_ms": result.wall_ms, "horizon": horizon, "error": result.error})
        return result
    finally:
        env.close()


def verify_pack(game_url: str, pack: dict[str, Any], headless: bool = True,
                offline: Any = None) -> dict[str, Any]:
    """新开一个浏览器实例重放 —— 不复用录制时的进程，否则"关掉重开也能复现"没被真的测。"""
    env = BrowserEnv(game_url, headless=headless, offline=offline)
    try:
        env.start()
        return replay(env, pack)
    finally:
        env.close()


def run_seed_episode(
    game_url: str,
    seed: int,
    policy: Policy,
    out_dir: Path,
    max_steps: int = 120,
    headless: bool = True,
    offline: Any = None,
) -> dict[str, Any]:
    """跑一局并落盘复现包，返回可 JSON 序列化的一行读数。"""
    res = run_episode(game_url, seed, policy, max_steps=max_steps,
                      headless=headless, offline=offline)
    row: dict[str, Any] = {
        "seed": seed, "policy": res.policy, "steps": res.steps, "frames": res.frames,
        "distinct_states": res.distinct_states, "reached_over": res.reached_over,
        "reached_win": res.reached_win, "wall_ms": res.wall_ms, "probes": res.probes,
        "policy_trace": res.policy_trace or {},
        "defect": None, "pack_id": None, "replayed": None, "error": res.error,
        "render_note": res.render_note,
    }
    if res.defect:
        row["defect"] = {"kind": res.defect["kind"], "signature": res.defect["signature"]}
        if res.pack:
            v = verify_pack(game_url, res.pack, headless=headless, offline=offline)
            res.pack["verification"] = v
            from .trace import pack_id

            pid = pack_id(res.pack)
            save_pack(res.pack, out_dir / f"{res.policy}-{seed}-{pid}.json")
            row["pack_id"] = pid
            row["replayed"] = v["replayed"]
    return row


def sweep(
    game_url: str,
    seeds: list[int],
    policy_factory: Callable[[int], Policy],
    out_dir: Path,
    max_steps: int = 120,
    headless: bool = True,
    offline: Any = None,
) -> dict[str, Any]:
    """一个游戏 × 多个种子扫一遍，落盘所有开火的复现包。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [
        run_seed_episode(game_url, seed, policy_factory(seed), out_dir,
                         max_steps=max_steps, headless=headless, offline=offline)
        for seed in seeds
    ]
    return {"game": game_url, "episodes": rows}
