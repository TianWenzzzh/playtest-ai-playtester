"""运行历史：一次分析的决策点、工具调用与产物。

只做持久化，不碰浏览器；UI 与导出都从这里读同一条记录。
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class RunEvent:
    seq: int
    at: str
    kind: str
    title: str
    detail: dict = field(default_factory=dict)
    artifact: str | None = None


@dataclass
class RunRecord:
    run_id: str
    game: str
    seed: int
    status: str
    started_at: str
    finished_at: str | None = None
    summary: str = ""
    pack_path: str | None = None
    events: list[RunEvent] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "game": self.game,
            "seed": self.seed,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "summary": self.summary,
            "pack_path": self.pack_path,
            "events": [vars(event) for event in self.events],
        }


class RunStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                  run_id TEXT PRIMARY KEY, game TEXT NOT NULL, seed INTEGER NOT NULL,
                  status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
                  summary TEXT NOT NULL DEFAULT '', pack_path TEXT
                );
                CREATE TABLE IF NOT EXISTS events (
                  run_id TEXT NOT NULL, seq INTEGER NOT NULL, at TEXT NOT NULL,
                  kind TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL,
                  artifact TEXT, PRIMARY KEY(run_id, seq)
                );
                """
            )

    @contextmanager
    def _conn(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            yield db
            db.commit()
        finally:
            db.close()

    def create(self, game: str, seed: int) -> RunRecord:
        run = RunRecord(uuid.uuid4().hex, game, int(seed), "running", _now())
        with self._conn() as db:
            db.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)",
                (run.run_id, run.game, run.seed, run.status, run.started_at,
                 None, "", None),
            )
        return run

    def append(self, run_id: str, event: RunEvent) -> None:
        with self._conn() as db:
            if db.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone() is None:
                raise KeyError(run_id)
            db.execute(
                "INSERT INTO events VALUES(?,?,?,?,?,?,?)",
                (run_id, event.seq, event.at, event.kind, event.title,
                 json.dumps(event.detail, ensure_ascii=False), event.artifact),
            )

    def finish(self, run_id: str, status: str, summary: str = "",
               pack_path: str | None = None) -> None:
        with self._conn() as db:
            db.execute(
                "UPDATE runs SET status=?, finished_at=?, summary=?, pack_path=? "
                "WHERE run_id=?",
                (status, _now(), summary, pack_path, run_id),
            )

    def get(self, run_id: str) -> RunRecord | None:
        with self._conn() as db:
            row = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                return None
            events = [
                RunEvent(int(item["seq"]), item["at"], item["kind"], item["title"],
                         json.loads(item["detail"]), item["artifact"])
                for item in db.execute(
                    "SELECT * FROM events WHERE run_id=? ORDER BY seq", (run_id,))
            ]
        return RunRecord(row["run_id"], row["game"], int(row["seed"]), row["status"],
                         row["started_at"], row["finished_at"], row["summary"],
                         row["pack_path"], events)

    def count(self) -> int:
        with self._conn() as db:
            return int(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0])

    def list(self, limit: int = 20) -> list[RunRecord]:
        with self._conn() as db:
            rows = db.execute(
                "SELECT run_id FROM runs ORDER BY started_at DESC LIMIT ?", (int(limit),)
            ).fetchall()
        result = []
        for row in rows:
            record = self.get(row["run_id"])
            if record is not None:
                result.append(record)
        return result

    def compare(self, run_a: str, run_b: str) -> dict:
        a = self.get(run_a)
        b = self.get(run_b)
        if a is None or b is None:
            raise KeyError("run not found")
        return self.compare_records(a, b)

    @staticmethod
    def compare_records(a: RunRecord, b: RunRecord) -> dict:
        def defects(run: RunRecord) -> int:
            return sum(1 for event in run.events if event.kind == "defect")

        def metric(run: RunRecord, key: str):
            values = [event.detail[key] for event in run.events
                      if event.kind == "metric" and key in event.detail]
            return values[-1] if values else None

        def episode(run: RunRecord) -> dict:
            values = [event.detail for event in run.events if event.kind == "episode_done"]
            return values[-1] if values else {}

        def coverage(run: RunRecord):
            return metric(run, "coverage")

        ep_a, ep_b = episode(a), episode(b)
        return {
            "run_a": a.run_id,
            "run_b": b.run_id,
            "defects": defects(b) - defects(a),
            "defects_a": defects(a),
            "defects_b": defects(b),
            "status_changed": a.status != b.status,
            "coverage_a": coverage(a),
            "coverage_b": coverage(b),
            "states_a": ep_a.get("distinct_states"),
            "states_b": ep_b.get("distinct_states"),
            "horizon_a": ep_a.get("horizon"),
            "horizon_b": ep_b.get("horizon"),
            "wall_ms_a": ep_a.get("wall_ms"),
            "wall_ms_b": ep_b.get("wall_ms"),
            "tokens_a": metric(a, "tokens"),
            "tokens_b": metric(b, "tokens"),
            "cost_a": metric(a, "cost"),
            "cost_b": metric(b, "cost"),
            "summary_a": a.summary,
            "summary_b": b.summary,
        }
