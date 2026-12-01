"""修复 Agent —— 赛题 A「须展示至少一次基于执行反馈的修改」的落地。

范围刻意收窄：不承诺通用自动修 bug，只承诺
  「针对一个可回放的失败，做出一次经过重跑验证的修改」。

这条流水线里真正值钱的是**验证**那一半，不是生成那一半：
  补丁打完 → 用同一 (seed, 动作前缀) 重跑 → 缺陷判据不再开火
          → 其余种子没有引入新缺陷
          → 其余种子没有跑炸
这三条都进 fix_verdict 的布尔值（不是只进备注）；少任何一条，"我修好了"
就只是模型的一句话，甚至只是"把判据关掉"。

边界（刻意收窄，免得文档串吹出实现没有的腿）：
  · 只修"一个游戏的一个可回放缺陷"。补丁只写进 staged 的游戏副本，检测器在
    工具侧（detectors.probe_deadend 读 GSPP 快照），所以不承诺"其余植入缺陷
    类型仍在原位开火"—— 单游戏补丁碰不到别的游戏，也关不掉工具侧检测器。
  · regression 跑的是打完补丁的缺陷臂（patched_url 无 query ⇒ 默认 maxgap=6），
    不是干净臂；"干净臂仍然沉默"需要臂注册表耦合，超出本次范围，未实现。

补丁生成器可插拔：
  LLMProposer    需要推理端点
  ManualProposer 由人给补丁 —— 用来在拿不到端点时先把验证机器验一遍
🔴 用 ManualProposer 跑出来的结果，报告里必须写"补丁由人工提供"，不许记到模型头上。
"""
from __future__ import annotations

import json
import pathlib
import shutil
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from .agent import CuriosityPolicy, diagnose_outcome, run_episode
from .env import BrowserEnv


class Proposer(Protocol):
    name: str

    def propose(self, pack: dict[str, Any], sources: dict[str, str],
                feedback: dict[str, Any] | None = None) -> dict[str, Any] | None: ...


class ManualProposer:
    """人给补丁。用来单独验验证机器本身，不掺模型。"""

    name = "manual"

    def __init__(self, patch: dict[str, Any]) -> None:
        self._patch = patch

    def propose(self, pack, sources, feedback=None):
        return self._patch


class LLMProposer:
    """模型出最小补丁。

    约束：只允许"精确替换一段原文"，不允许输出整份文件 ——
    整份重写会让 diff 无法审查，也没法断言"只动了必须动的"。
    """

    name = "llm"
    PROMPT_VERSION = "fix-proposer/2"

    def __init__(self, client: Any = None, max_diff_chars: int = 1200) -> None:
        from .llm import LLMClient

        self.client = client or LLMClient()
        self.max_diff_chars = max_diff_chars

    def propose(self, pack, sources, feedback=None):
        if not self.client.cfg.available():
            return None
        defect = pack["defect"]
        joined = "\n\n".join(
            f"--- {path} ---\n{txt}" for path, txt in sources.items() if len(txt) < 20000
        )
        messages = [
            {"role": "system", "content": (
                "你在修一个 HTML5 小游戏的缺陷。只输出 JSON："
                '{"path": "...", "old": "<必须逐字来自原文且全文只出现一次>", '
                '"new": "<替换后的原文>", "explanation": "<一句话>"}\n'
                "不要重写整个文件，不要顺手改无关的地方。"
                "如果给出执行反馈，必须针对失败原因修改上一版补丁，不能原样重复。"
            )},
            {"role": "user", "content": json.dumps({
                "defect_kind": defect["kind"],
                "defect_signature": defect["signature"],
                "defect_detail": defect.get("detail", {}).get("state"),
                "seed": pack["initial_state"]["seed"],
                "source_files": joined[:12000],
                "execution_feedback": feedback,
            }, ensure_ascii=False)},
        ]
        obj = None
        from .llm import parse_json_object

        for _ in range(2):
            raw = self.client.complete(messages, max_tokens=2000)
            obj = parse_json_object(raw)
            if obj and obj.get("path") and "old" in obj and "new" in obj:
                break
            obj = None
        if not obj:
            return None
        return {
            "path": str(obj["path"]),
            "old": str(obj["old"]),
            "new": str(obj["new"]),
            "explanation": str(obj.get("explanation", ""))[:300],
            "proposer": self.name,
        }


@dataclass
class FixAttempt:
    number: int
    result: FixResult | None = None
    error_code: str | None = None
    cost: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "attempt": self.number,
            "result": self.result._to_json(include_attempts=False) if self.result is not None else None,
            "error_code": self.error_code,
            "cost": self.cost,
        }


@dataclass
class FixResult:
    ok: bool
    proposer: str
    patch: dict[str, Any]
    defect_before: dict[str, Any] | None
    defect_after: dict[str, Any] | None
    regression: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    attempts: list[FixAttempt] = field(default_factory=list)
    defect_check: str = "clear"
    defect_check_reason: str = ""

    def to_json(self) -> dict[str, Any]:
        return self._to_json(include_attempts=True)

    def _to_json(self, *, include_attempts: bool) -> dict[str, Any]:
        data = {
            "ok": self.ok,
            "proposer": self.proposer,
            "patch": {k: v for k, v in self.patch.items() if k in ("path", "old", "new", "explanation")},
            "defect_before": _brief(self.defect_before),
            "defect_after": _brief(self.defect_after),
            "regression": self.regression,
            "notes": self.notes,
            "defect_check": self.defect_check,
            "defect_check_reason": self.defect_check_reason,
        }
        if include_attempts:
            data["attempts"] = [attempt.to_json() for attempt in self.attempts]
        return data


def _brief(d: dict[str, Any] | None) -> dict[str, Any] | None:
    if not d:
        return None
    return {"kind": d.get("kind"), "signature": d.get("signature"), "step": d.get("found_by_step")}


def stage_sources(game_dir: pathlib.Path, dest: pathlib.Path) -> dict[str, str]:
    """把游戏复制到一处再改 —— 不许在原始夹具上动刀，否则负控失败时无法还原。"""
    dest.mkdir(parents=True, exist_ok=True)
    sources: dict[str, str] = {}
    for f in sorted(game_dir.rglob("*")):
        if f.is_dir():
            continue
        rel = f.relative_to(game_dir)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, target)
        if f.suffix.lower() in (".html", ".js", ".css", ".json", ".md"):
            sources[str(rel).replace("\\", "/")] = f.read_text(encoding="utf-8", errors="replace")
    return sources


class PatchRejected(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.patch: dict[str, Any] = {}
        self.attempts: list[FixAttempt] = []


def apply_patch(staged: pathlib.Path, patch: dict[str, Any], allowed_paths: set[str]) -> None:
    """逐字替换，且断言锚点恰好出现一次。"""
    rel = patch.get("path")
    if (not isinstance(rel, str) or not rel or rel.startswith("/") or ":" in rel
            or "\\" in rel or "\0" in rel
            or any(part in {"", ".", ".."} for part in rel.split("/"))
            or rel not in allowed_paths):
        raise PatchRejected("patch_path_not_allowed", f"补丁目标不在受信源文件白名单中: {rel!r}")
    root = staged.resolve()
    path = (staged / rel).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise PatchRejected("patch_path_outside_staged", f"补丁目标不是 staged 内的文件: {rel!r}")
    text = path.read_text(encoding="utf-8")
    old, new = patch["old"], patch["new"]
    if old == new:
        raise PatchRejected("patch_is_noop", "补丁是空操作（old == new），这类'修复'永远不会改变判据")
    n = text.count(old)
    if n != 1:
        raise PatchRejected("anchor_not_unique",
                            f"锚点出现 {n} 次，要求恰好 1 次：{patch['path']} :: {old[:60]!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def rerun_defect(url: str, pack: dict[str, Any], horizon: int = 12) -> dict[str, Any]:
    """用同一 (seed, 走到缺陷局面的动作前缀) 重跑，并保留不可判定状态。"""
    prefix = (pack["defect"].get("detail", {}).get("witness_prefix")
              or [a["action"] for a in pack["actions"]])
    seed = pack["initial_state"]["seed"]
    try:
        return diagnose_outcome(url, seed, prefix, horizon=horizon)
    except Exception:
        return {"status": "inconclusive", "reason": "execution_error", "defect": None}


def regression(staged_url: str, seeds: list[int], max_steps: int = 40,
               progress: Callable[[dict], None] | None = None) -> dict[str, Any]:
    """打完补丁后跑其余种子：不许引入新缺陷。"""
    kinds: dict[str, int] = {}
    errors = 0
    total = len(seeds)
    for i, s in enumerate(seeds, 1):
        if progress is not None:
            progress({"type": "regression", "done": i - 1, "total": total, "seed": s})
        r = run_episode(staged_url, s, CuriosityPolicy(s), max_steps=max_steps)
        if r.error:
            errors += 1
        if r.defect:
            kinds[r.defect["kind"]] = kinds.get(r.defect["kind"], 0) + 1
        if progress is not None:
            progress({"type": "regression", "done": i, "total": total, "seed": s,
                      "defect": (r.defect or {}).get("kind"), "error": bool(r.error)})
    return {"seeds": len(seeds), "defects": kinds, "errors": errors}


def fix_verdict(after: dict[str, Any] | None, reg: dict[str, Any],
                defect_check: str = "clear", reason: str = "") -> tuple[bool, list[str]]:
    """"修好了"必须由明确 clear、无回归缺陷、无回归错误三条腿共同支撑。"""
    if defect_check == "inconclusive":
        return False, [f"缺陷复验不可判定：{reason or '原因未记录'}"]
    if defect_check == "defect":
        return False, [f"缺陷仍存在：{after['kind'] if after else '详情缺失'}"]
    if defect_check != "clear":
        return False, [f"缺陷复验状态无效：{defect_check}"]
    if after:
        return False, [f"缺陷仍存在：{after['kind']}"]
    if reg.get("defects"):
        return False, [f"引入回归：其余种子出现新缺陷 {reg['defects']}"]
    if reg.get("errors"):
        return False, [f"其余种子有 {reg['errors']} 局跑炸 —— 崩溃不是'修好了'的一部分"]
    return True, ["缺陷判据不再开火"]


def _fix_once(
    game_dir: pathlib.Path,
    pack: dict[str, Any],
    proposer: Proposer,
    workdir: pathlib.Path,
    regression_seeds: list[int] | None = None,
    expected_source_digest: str | None = None,
    feedback: dict[str, Any] | None = None,
    progress: Callable[[dict], None] | None = None,
) -> FixResult:
    game_dir = game_dir.resolve()
    staged = workdir / "staged"
    if staged.exists():
        shutil.rmtree(staged)
    sources = stage_sources(game_dir, staged)
    if expected_source_digest is not None:
        from tools.certify import source_digest

        if source_digest(staged) != expected_source_digest:
            raise PatchRejected("source_digest_drift", "staged 源码摘要与审批时不一致")

    if feedback is None:
        patch = proposer.propose(pack, sources)
    else:
        patch = proposer.propose(pack, sources, feedback=feedback)
    if not patch:
        stat = getattr(getattr(proposer, "client", None), "stat", None)
        last_error = getattr(stat, "last_error", "")
        from .llm import safe_client_error

        return FixResult(
            ok=False, proposer=proposer.name, patch={},
            defect_before=pack["defect"], defect_after=None,
            notes=[f"{proposer.name} 未给出补丁",
                   safe_client_error(last_error) if last_error else ""],
        )
    patch.setdefault("proposer", proposer.name)

    try:
        apply_patch(staged, patch, set(sources))
    except PatchRejected as exc:
        exc.patch = {k: v for k, v in patch.items() if k in ("path", "old", "new", "explanation")}
        raise
    patched_url = (staged / "index.html").resolve().as_uri()

    outcome = rerun_defect(patched_url, pack)
    if not isinstance(outcome, dict) or outcome.get("status") not in ("defect", "clear", "inconclusive"):
        outcome = {"status": "inconclusive", "reason": "invalid_outcome", "defect": None}
    after = outcome.get("defect")
    defect_check = outcome["status"]
    defect_check_reason = str(outcome.get("reason") or "")
    reg = regression(patched_url, regression_seeds or [pack["initial_state"]["seed"] + i for i in range(1, 6)],
                     progress=progress)

    ok, why = fix_verdict(after, reg, defect_check, defect_check_reason)
    notes = list(why)
    if patch.get("proposer") == "manual":
        notes.append("补丁由人工提供，本次验证的是验证机器本身，不是模型的修复能力")

    return FixResult(
        ok=ok,
        proposer=patch.get("proposer", proposer.name),
        patch=patch,
        defect_before=pack["defect"],
        defect_after=after,
        regression=reg,
        notes=notes,
        defect_check=defect_check,
        defect_check_reason=defect_check_reason,
    )


_COST_FIELDS = {
    "calls": "calls",
    "failures": "failures",
    "prompt_tokens": "total_prompt_tokens",
    "completion_tokens": "total_completion_tokens",
    "total_ms": "total_ms",
}


def _cost_snapshot(proposer: Proposer) -> dict[str, int]:
    stat = getattr(getattr(proposer, "client", None), "stat", None)
    return {field: int(getattr(stat, attribute, 0) or 0)
            for field, attribute in _COST_FIELDS.items()}


def _cost_delta(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    return {field: after[field] - before[field] for field in _COST_FIELDS}


def _rejection_feedback(number: int, error: PatchRejected) -> dict[str, Any]:
    return {
        "attempt": number,
        "error_code": error.code,
        "rejected_patch": error.patch,
    }


def _result_feedback(number: int, result: FixResult) -> dict[str, Any]:
    return {
        "attempt": number,
        "defect_after": result.defect_after,
        "regression": result.regression,
        "patch": {k: v for k, v in result.patch.items()
                  if k in ("path", "old", "new", "explanation")},
        "notes": result.notes,
    }


def fix(
    game_dir: pathlib.Path,
    pack: dict[str, Any],
    proposer: Proposer,
    workdir: pathlib.Path,
    regression_seeds: list[int] | None = None,
    expected_source_digest: str | None = None,
    max_revisions: int = 0,
    feedback: dict[str, Any] | None = None,
    progress: Callable[[dict], None] | None = None,
) -> FixResult:
    if max_revisions < 0:
        raise ValueError("max_revisions must be non-negative")

    attempts: list[FixAttempt] = []
    next_feedback = feedback
    last_result: FixResult | None = None
    last_error: PatchRejected | None = None

    for index in range(max_revisions + 1):
        before = _cost_snapshot(proposer)
        try:
            last_result = _fix_once(
                game_dir, pack, proposer, workdir,
                regression_seeds=regression_seeds,
                expected_source_digest=expected_source_digest,
                feedback=next_feedback,
                progress=progress,
            )
            last_error = None
        except PatchRejected as exc:
            last_result = None
            last_error = exc
        except Exception as exc:
            attempts.append(FixAttempt(
                number=index + 1,
                error_code="execution_error",
                cost=_cost_delta(before, _cost_snapshot(proposer)),
            ))
            exc.attempts = attempts
            raise
        attempt = FixAttempt(
            number=index + 1,
            result=last_result,
            error_code=last_error.code if last_error is not None else None,
            cost=_cost_delta(before, _cost_snapshot(proposer)),
        )
        attempts.append(attempt)

        if last_result is not None and last_result.ok:
            break
        if index >= max_revisions:
            break
        if last_error is not None:
            if last_error.code == "source_digest_drift":
                break
            next_feedback = _rejection_feedback(index + 1, last_error)
        elif last_result is not None and last_result.patch:
            next_feedback = _result_feedback(index + 1, last_result)
        else:
            break

    if last_error is not None:
        last_error.attempts = attempts
        raise last_error
    if last_result is None:
        raise RuntimeError("fix loop produced no result")
    last_result.attempts = attempts
    return last_result
