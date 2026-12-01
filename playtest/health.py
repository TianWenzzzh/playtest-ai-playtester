"""最小公开健康检查，不暴露模型配置或凭据。"""
from __future__ import annotations

from pathlib import Path

from tools.certify import source_digest

from .llm import LLMConfig
from .runs import RunStore

ROOT = Path(__file__).resolve().parent.parent


def health_payload(
    root: Path | None = None,
    store: RunStore | None = None,
    config: LLMConfig | None = None,
) -> dict:
    root = root or ROOT
    store = store or RunStore(root / "out" / "ui" / "runs.sqlite3")
    config = config or LLMConfig.from_env()
    return {
        "status": "ok",
        "digest": source_digest(root),
        "model": "configured" if config.available() else "degraded",
        "runs": store.count(),
    }
