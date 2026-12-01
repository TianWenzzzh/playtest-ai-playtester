"""运行报告导出：只从 RunRecord 读，不重跑浏览器、不调用模型。"""
from __future__ import annotations

import json
from pathlib import Path

from .runs import RunRecord

SCHEMA = "playtest/run-export/1"


def render_json(run: RunRecord) -> str:
    return json.dumps({
        "schema": SCHEMA,
        "run_id": run.run_id,
        "game": run.game,
        "seed": run.seed,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "summary": run.summary,
        "pack_path": run.pack_path,
        "events": [vars(event) for event in run.events],
    }, ensure_ascii=False, indent=2)


def render_markdown(run: RunRecord) -> str:
    lines = [
        f"# PlayTest 运行报告 · {run.game}",
        "",
        f"- run_id: `{run.run_id}`",
        f"- seed: `{run.seed}` · status: `{run.status}`",
        f"- 时间: {run.started_at} → {run.finished_at}",
        f"- 结论: {run.summary or '（未填写）'}",
        f"- 复现包: `{run.pack_path or '未生成'}`",
        "",
        "## 过程",
    ]
    for event in run.events:
        lines += [
            f"### {event.seq + 1}. {event.title} `{event.kind}`",
            "```json",
            json.dumps(event.detail, ensure_ascii=False, indent=2),
            "```",
        ]
    return "\n".join(lines) + "\n"


def write_export(run: RunRecord, root: Path) -> tuple[Path, Path]:
    directory = root / "exports" / run.run_id
    directory.mkdir(parents=True, exist_ok=True)
    markdown = directory / "report.md"
    payload = directory / "report.json"
    markdown.write_text(render_markdown(run), encoding="utf-8")
    payload.write_text(render_json(run), encoding="utf-8")
    return markdown, payload
