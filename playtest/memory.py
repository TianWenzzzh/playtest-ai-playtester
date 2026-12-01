"""精确证据记忆 + 工具调用 trace。

两条规矩不能让步：
1. 记忆只在「同源码摘要 + 同复现包 + 同缺陷签名 + 同工具版本」时命中 —— 差一点都不算；
2. 命中也只是提示，不是结论 —— 补丁仍然要走人工审批，并在本次执行里重新复验。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def memory_key(*, source_digest: str, pack_id: str, defect_signature: str,
               tool_version: str) -> str:
    payload = json.dumps({
        "source_digest": source_digest,
        "pack_id": pack_id,
        "defect_signature": defect_signature,
        "tool_version": tool_version,
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class _SqliteBase:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _conn(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


class EvidenceMemory(_SqliteBase):
    """已验证修复结果的精确记忆。"""

    def __init__(self, path: Path | str) -> None:
        super().__init__(path)
        with self._conn() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS evidence_memory (
                  key TEXT PRIMARY KEY, source_digest TEXT NOT NULL, pack_id TEXT NOT NULL,
                  defect_signature TEXT NOT NULL, tool_version TEXT NOT NULL,
                  patch TEXT NOT NULL, ok INTEGER NOT NULL, defect_check TEXT NOT NULL,
                  regression TEXT NOT NULL, notes TEXT NOT NULL, cost TEXT NOT NULL,
                  created_at TEXT NOT NULL, hits INTEGER NOT NULL DEFAULT 0
                );
                """
            )

    def record(self, *, source_digest: str, pack_id: str, defect_signature: str,
               tool_version: str, patch: dict[str, Any], ok: bool, defect_check: str,
               regression: dict[str, Any], notes: list[str], cost: dict[str, Any]) -> str:
        key = memory_key(source_digest=source_digest, pack_id=pack_id,
                         defect_signature=defect_signature, tool_version=tool_version)
        with self._conn() as db:
            db.execute(
                "INSERT OR REPLACE INTO evidence_memory(key, source_digest, pack_id, "
                "defect_signature, tool_version, patch, ok, defect_check, regression, notes, "
                "cost, created_at, hits) VALUES(?,?,?,?,?,?,?,?,?,?,?,?, "
                "COALESCE((SELECT hits FROM evidence_memory WHERE key=?), 0))",
                (key, source_digest, pack_id, defect_signature, tool_version,
                 json.dumps(patch, ensure_ascii=False), 1 if ok else 0, defect_check,
                 json.dumps(regression, ensure_ascii=False),
                 json.dumps(notes, ensure_ascii=False),
                 json.dumps(cost, ensure_ascii=False), _now(), key),
            )
        return key

    def lookup(self, *, source_digest: str, pack_id: str, defect_signature: str,
               tool_version: str, only_verified: bool = True) -> dict[str, Any] | None:
        key = memory_key(source_digest=source_digest, pack_id=pack_id,
                         defect_signature=defect_signature, tool_version=tool_version)
        with self._conn() as db:
            row = db.execute(
                "SELECT * FROM evidence_memory WHERE key=?", (key,)).fetchone()
            if row is None or (only_verified and not row["ok"]):
                return None
            db.execute("UPDATE evidence_memory SET hits=hits+1 WHERE key=?", (key,))
        return {
            "key": key,
            "patch": json.loads(row["patch"]),
            "ok": bool(row["ok"]),
            "defect_check": row["defect_check"],
            "regression": json.loads(row["regression"]),
            "notes": json.loads(row["notes"]),
            "cost": json.loads(row["cost"]),
            "created_at": row["created_at"],
        }

    def stats(self) -> dict[str, int]:
        with self._conn() as db:
            entries = int(db.execute("SELECT COUNT(*) FROM evidence_memory").fetchone()[0])
            verified = int(db.execute(
                "SELECT COUNT(*) FROM evidence_memory WHERE ok=1").fetchone()[0])
        return {"entries": entries, "verified": verified}


class TraceLog(_SqliteBase):
    """追加式工具调用 trace：谁、什么时候、花了多少、结果是什么。"""

    def __init__(self, path: Path | str) -> None:
        super().__init__(path)
        with self._conn() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS tool_trace (
                  seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
                  tool TEXT NOT NULL, inputs TEXT NOT NULL, output TEXT NOT NULL,
                  cost TEXT NOT NULL, wall_ms INTEGER NOT NULL, at TEXT NOT NULL
                );
                """
            )

    def record(self, *, run_id: str, tool: str, inputs: dict[str, Any],
               output: dict[str, Any], cost: dict[str, Any], wall_ms: int) -> None:
        with self._conn() as db:
            db.execute(
                "INSERT INTO tool_trace(run_id, tool, inputs, output, cost, wall_ms, at) "
                "VALUES(?,?,?,?,?,?,?)",
                (run_id, tool, json.dumps(inputs, ensure_ascii=False, default=str),
                 json.dumps(output, ensure_ascii=False, default=str),
                 json.dumps(cost, ensure_ascii=False, default=str), int(wall_ms), _now()),
            )

    def list(self, run_id: str) -> list[dict[str, Any]]:
        with self._conn() as db:
            rows = db.execute(
                "SELECT * FROM tool_trace WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
        return [{
            "seq": int(row["seq"]),
            "run_id": row["run_id"],
            "tool": row["tool"],
            "inputs": json.loads(row["inputs"]),
            "output": json.loads(row["output"]),
            "cost": json.loads(row["cost"]),
            "wall_ms": int(row["wall_ms"]),
            "at": row["at"],
        } for row in rows]

    def page(self, run_id: str, *, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit 必须是正整数")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset 必须是非负整数")
        with self._conn() as db:
            total = int(db.execute(
                "SELECT COUNT(*) FROM tool_trace WHERE run_id=?", (run_id,)).fetchone()[0])
            rows = db.execute(
                "SELECT * FROM tool_trace WHERE run_id=? ORDER BY seq LIMIT ? OFFSET ?",
                (run_id, limit, offset)).fetchall()
        return {"total": total, "items": [{
            "seq": int(row["seq"]),
            "run_id": row["run_id"],
            "tool": row["tool"],
            "inputs": json.loads(row["inputs"]),
            "output": json.loads(row["output"]),
            "cost": json.loads(row["cost"]),
            "wall_ms": int(row["wall_ms"]),
            "at": row["at"],
        } for row in rows]}

    def total_wall_ms(self, run_id: str) -> int:
        return sum(row["wall_ms"] for row in self.list(run_id))
