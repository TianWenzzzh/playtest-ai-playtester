"""从运行记录生成 GitHub Issue 草稿，不创建远端 Issue。"""
from __future__ import annotations

from pathlib import Path

from .runs import RunRecord


def render_issue(run: RunRecord, pack: dict | None) -> str:
    defect = next((event for event in run.events if event.kind == "defect"), None)
    kind = defect.detail.get("kind", "unknown") if defect else "unknown"
    steps = (defect.detail.get("witness_prefix") or defect.detail.get("witness")) if defect else None
    if not steps and pack:
        steps = [action["action"] for action in pack.get("actions", [])
                 if isinstance(action, dict) and isinstance(action.get("action"), str)]
    reproduction = "\n".join(f"{index}. `{step}`" for index, step in enumerate(steps or [], 1))
    signature = (pack.get("signature") if pack else None) or (defect.detail.get("signature") if defect else None)
    lines = [
        f"## [{kind}] {run.game} · seed={run.seed}",
        "",
        f"- run_id: `{run.run_id}`",
        f"- 状态: `{run.status}`",
        f"- 复现包: {run.pack_path if pack is not None else '未生成'}",
        f"- 证据签名: `{signature}`" if signature else "- 证据签名: 未生成",
        f"- 证据摘要: {run.summary or '（无）'}",
        "",
        "### 复现步骤",
        reproduction or "未采集",
        "",
        "> 由 PlayTest 生成；未自动创建 Issue。",
    ]
    return "\n".join(lines) + "\n"


def write_issue(run: RunRecord, pack: dict | None, root: Path) -> Path:
    path = root / "exports" / run.run_id / "issue.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_issue(run, pack), encoding="utf-8")
    return path
