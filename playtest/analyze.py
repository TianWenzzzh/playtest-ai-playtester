"""创作者面游戏分析：读码＋试玩观察 → LLM 人话体检报告。

诚实口径（不可削弱）：
  · 优化建议是 LLM 主观产出，每条标「AI 建议·供参考」，且只展示引用已核验的真实源码或动作轨迹。
  · 确定性报错/崩溃单独分区（来自 run_episode.defect，可复现）；无则如实写「未发现」（诚实负）。
  · 模型端点不可用 → degraded 标注，不伪装实跑。
  · 不冒领「AI 更会发现缺陷／试玩臂语义增量」（#36 实测负）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .evidence import _numbered_sources_with_context, source_files, validate_evidence
from .llm import LLMClient, parse_json_object, safe_client_error

CATEGORIES = ("玩法", "平衡", "UX", "代码")


@dataclass
class Suggestion:
    category: str
    problem: str
    suggestion: str
    priority: str
    code_ref: str
    evidence: dict[str, Any] = field(default_factory=dict)
    evidence_text: str = ""


@dataclass(frozen=True)
class AnalysisOutcome:
    report: str
    pack_path: str | None = None


@dataclass
class AnalysisReport:
    summary: str
    detected_issues: list = field(default_factory=list)
    suggestions: list = field(default_factory=list)
    play_stats: dict = field(default_factory=dict)
    degraded: bool = False
    degrade_reason: str = ""
    unconfigured: bool = False
    rejected_suggestions: list[dict[str, Any]] = field(default_factory=list)
    evidence_counts: dict[str, int] = field(default_factory=dict)
    usage: dict[str, int] = field(default_factory=dict)
    critic: dict[str, Any] = field(default_factory=dict)


def _read_sources(game_dir: Path, limit: int = 22000) -> str:
    # 兼容既有调用方与测试：保留未编号的原文视图；分析 prompt 使用带行号上下文。
    parts = [f"// {path}\n{content}" for path, content in source_files(game_dir).items()]
    return "\n\n".join(parts)[:limit]


def _prompt(sources: str, obs: dict) -> list:
    sys = ("你是资深游戏优化顾问。基于游戏源码与 AI 试玩观察，给出具体、可落地的优化建议。"
           "只输出 JSON。每条建议必须带 evidence，不得输出 code_ref，不得空泛。"
           "category 限于 玩法/平衡/UX/代码。建议是主观参考，不是缺陷断言。")
    usr = (f"游戏源码:\n{sources}\n\nAI 试玩观察:\n{json.dumps(obs, ensure_ascii=False)}\n\n"
           "evidence 只能是以下两种精确 JSON 形状之一：\n"
           '{"type": "source", "path": "js/game_manager.js", "line_start": 9, '
           '"line_end": 9, "excerpt": ""}\n'
           '{"type": "behavior", "start_step": 1, "end_step": 1, "relation": "changed"}\n'
           "源码 excerpt 必须逐字复制完整编号行中 `行号: ` 后的内容，保留缩进与空行，不含行号。"
           "behavior 的 start_step/end_step 使用从 1 开始的实际录制步骤；relation 只能是 changed 或 unchanged。"
           "只能引用上面实际显示的源码和 action_trace 中真实连续的动作；不得编造动作或哈希。\n"
           '输出 JSON: {"summary":"一句话人话总结","suggestions":[{"category":"","problem":"",'
           '"suggestion":"","priority":"高/中/低","evidence":{}}]}')
    return [{"role": "system", "content": sys}, {"role": "user", "content": usr}]


def _safe_degrade_reason(last_error: Any) -> str:
    return safe_client_error(last_error) if last_error else "模型返回无法解析"


def _critic_verdict(*, degraded: bool = False, submitted: int = 0,
                    accepted: int = 0, rejected: int = 0) -> dict[str, Any]:
    if degraded:
        status = "not_run"
    elif accepted and rejected:
        status = "revised"
    elif accepted:
        status = "passed"
    elif rejected:
        status = "blocked"
    else:
        status = "no_suggestions"
    return {"role": "Critic", "status": status, "submitted": submitted,
            "accepted": accepted, "rejected": rejected}


def analyze_game(game_dir: Path, episode: Any, client: LLMClient,
                 cancelled: Callable[[], bool] | None = None,
                 usage: dict[str, int] | None = None,
                 progress: Callable[[dict], None] | None = None) -> AnalysisReport:
    detected: list = []
    stats: dict = {}
    if usage is None:
        usage = {}

    def finish(report: AnalysisReport) -> AnalysisReport:
        report.critic = _critic_verdict(
            degraded=report.degraded,
            submitted=report.evidence_counts.get("submitted", 0),
            accepted=report.evidence_counts.get("accepted", 0),
            rejected=report.evidence_counts.get("rejected", 0),
        )
        # 真实引用分型计数：只数通过核验的建议里 source / behavior 证据各几条。
        report.critic["source_refs"] = sum(
            1 for s in report.suggestions
            if isinstance(s.evidence, dict) and s.evidence.get("type") == "source")
        report.critic["behavior_refs"] = sum(
            1 for s in report.suggestions
            if isinstance(s.evidence, dict) and s.evidence.get("type") == "behavior")
        if progress is not None:
            progress({"type": "critic_review", **report.critic})
        return report

    if episode is not None:
        stats = {"steps": episode.steps, "states": episode.distinct_states,
                 "reached_over": getattr(episode, "reached_over", None),
                 "reached_win": getattr(episode, "reached_win", None)}
        if getattr(episode, "defect", None):
            detected.append(episode.defect)
    if not client.cfg.available():
        return finish(AnalysisReport(summary="（模型端点未配置，仅给出确定性检测；优化建议需配置模型）",
                                     detected_issues=detected, play_stats=stats,
                                     degraded=True, degrade_reason=client.cfg.reason_unavailable(),
                                     unconfigured=True, usage=usage))
    source_text, source_context = _numbered_sources_with_context(source_files(game_dir))
    obs = {"stats": stats, "defect": detected[0] if detected else None,
           "render_note": getattr(episode, "render_note", "") if episode else "",
           "action_trace": getattr(episode, "action_trace", []) if episode else []}
    options = {"cancelled": cancelled, "usage": usage} if cancelled is not None else {"usage": usage}
    raw = client.complete(_prompt(source_text, obs), force_json=True, max_tokens=2000, **options)
    data = parse_json_object(raw)
    if data is None:
        # 端点可用但调用失败（超时/HTTPError）或返回无法解析 ⇒ 降级标注，不静默空报告伪装实跑。
        err = getattr(getattr(client, "stat", None), "last_error", "")
        return finish(AnalysisReport(summary="（模型调用失败，仅给出确定性检测；优化建议暂不可用）",
                                     detected_issues=detected, play_stats=stats,
                                     degraded=True, degrade_reason=_safe_degrade_reason(err), usage=usage))
    submitted = data.get("suggestions", [])
    if not isinstance(submitted, list):
        submitted = []
    suggestions = []
    rejected_suggestions = []
    for i, item in enumerate(submitted):
        ref = item.get("evidence") if isinstance(item, dict) else None
        result = validate_evidence(ref, source_context, obs["action_trace"])
        if not result.valid:
            rejected_suggestions.append({"index": i, "reason": result.reason})
            continue
        suggestions.append(Suggestion(str(item.get("category", "代码")), str(item.get("problem", "")),
                                      str(item.get("suggestion", "")), str(item.get("priority", "中")),
                                      result.display, evidence=ref, evidence_text=result.display))
    evidence_counts = {"submitted": len(submitted), "accepted": len(suggestions),
                       "rejected": len(rejected_suggestions)}
    return finish(AnalysisReport(summary=str(data.get("summary", "")), detected_issues=detected,
                                 suggestions=suggestions, play_stats=stats,
                                 rejected_suggestions=rejected_suggestions,
                                 evidence_counts=evidence_counts, usage=usage))


def render_report_md(r: AnalysisReport, *, trial_completed: bool = True) -> str:
    lines = ["## 🎮 AI 体检报告", "", r.summary or "（无总结）", ""]
    if r.play_stats:
        lines.append(f"AI 试玩了 {r.play_stats.get('steps', 0)} 步，见到 {r.play_stats.get('states', 0)} 种状态。")
        lines.append("")
    lines.append("### 🔴 检测到的报错/崩溃（确定性，可复现）")
    if not trial_completed:
        lines.append("- 试玩未完成，本次无法判断是否有崩溃或报错。")
    elif r.detected_issues:
        for d in r.detected_issues:
            lines.append(f"- `{d.get('kind')}`：{d.get('detail', {}).get('note', '')}")
    else:
        lines.append("- 未发现崩溃/报错。（诚实负：不代表证明无缺陷，只是本次视界内未发现）")
    lines.append("")
    lines.append("### 💡 优化建议（AI 建议·供参考）")
    if r.degraded:
        if r.unconfigured:
            lines.append(f"- ⚠️ 模型端点未配置，优化建议暂不可用（{r.degrade_reason}）。")
        else:
            lines.append(f"- ⚠️ 模型调用失败，优化建议暂不可用（{r.degrade_reason}）。")
    elif r.suggestions:
        for s in r.suggestions:
            lines.append(f"- **[{s.category}·{s.priority}]** {s.problem} → {s.suggestion}")
            lines.append("")
            lines.append("  依据已核验：")
            lines.append("")
            for line in (s.evidence_text or s.code_ref).splitlines():
                lines.append(f"    {line}" if line else "")
            lines.append("")
    else:
        lines.append("- 本次未产出具体建议。")
    if r.critic:
        status = r.critic.get("status")
        accepted = r.critic.get("accepted", 0)
        rejected = r.critic.get("rejected", 0)
        verdict = {
            "passed": f"已通过：{accepted} 条建议的引用均可核验",
            "revised": f"已修订：采纳 {accepted} 条，丢弃 {rejected} 条无法核验的建议",
            "blocked": "已拦截：没有可核验建议可展示",
            "no_suggestions": "无建议可复核",
            "not_run": "未执行：模型建议不可用",
        }.get(status, "未执行")
        lines.extend(["", "### Critic 复核（证据门）", "",
                      f"- {verdict}。", "- 只核验引用可追溯性，不证明建议本身正确。"])
    rejected = r.evidence_counts.get("rejected", len(r.rejected_suggestions))
    if rejected:
        lines.append("")
        lines.append(f"另有 {rejected} 条建议因引用无法核验已丢弃（不会作为事实展示）。")
    return "\n".join(lines)