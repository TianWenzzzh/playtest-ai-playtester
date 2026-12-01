"""B-lite 持久化 Agent 运行时：显式任务图 + 节点检查点 + 幂等 + 能力授权 + 单写者。

对齐赛事「任务执行可靠 / 反馈修正有效 / 部署可复现」三句话：

- 任务图是显式的 —— 节点、依赖、工具、能力需求都写在图里，不靠隐式顺序；
- 节点完成即落盘（checkpoint）—— 进程重启后从最后一个完成的节点继续，不重复副作用；
- 幂等键 —— 同一个工具副作用只发生一次，续跑不会重复扣费或重复写盘；
- 能力授权 —— 工具声明它需要的能力，运行前先校验，缺能力在调用工具之前就被拒绝；
- 单写者 —— 一个 run 同时只允许一个写者（租约），接管必须显式；
- 摘要漂移拒绝恢复 —— 图或输入变了就不许接着跑，避免拿旧结论冒充新结论。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


class GraphError(ValueError):
    """任务图本身不合法（重名 / 缺依赖 / 有环）。"""


class WriterBusy(RuntimeError):
    """这个 run 已经有别的写者在跑。"""


class DigestDrift(RuntimeError):
    """图或输入的摘要变了 —— 不许拿旧检查点接着跑。"""


class NodeFailed(RuntimeError):
    """节点执行失败。"""

    def __init__(self, node: str, code: str, message: str = "") -> None:
        super().__init__(message or f"{node}: {code}")
        self.node = node
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class NodeSpec:
    name: str
    tool: str
    inputs: dict[str, Any] = field(default_factory=dict)
    deps: tuple[str, ...] = ()
    idempotency_key: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "tool": self.tool,
            "inputs": self.inputs,
            "deps": list(self.deps),
            "idempotency_key": self.idempotency_key,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NodeSpec":
        return cls(
            name=data["name"],
            tool=data["tool"],
            inputs=dict(data.get("inputs") or {}),
            deps=tuple(data.get("deps") or ()),
            idempotency_key=data.get("idempotency_key"),
        )


@dataclass
class TaskGraph:
    nodes: tuple[NodeSpec, ...]

    def __post_init__(self) -> None:
        self.nodes = tuple(self.nodes)

    @classmethod
    def from_json(cls, payload: str) -> "TaskGraph":
        data = json.loads(payload)
        return cls(nodes=tuple(NodeSpec.from_dict(item) for item in data["nodes"]))

    def as_dict(self) -> dict[str, Any]:
        return {"nodes": [node.as_dict() for node in self.nodes]}

    def node(self, name: str) -> NodeSpec:
        for node in self.nodes:
            if node.name == name:
                return node
        raise KeyError(name)

    def validate(self) -> None:
        names = [node.name for node in self.nodes]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise GraphError(f"重复节点：{duplicates}")
        known = set(names)
        for node in self.nodes:
            for dep in node.deps:
                if dep not in known:
                    raise GraphError(f"节点 {node.name} 依赖不存在的节点 {dep}")
        state: dict[str, int] = {}

        def visit(name: str, stack: list[str]) -> None:
            if state.get(name) == 2:
                return
            if state.get(name) == 1:
                raise GraphError("任务图有环：" + " -> ".join(stack + [name]))
            state[name] = 1
            for dep in self.node(name).deps:
                visit(dep, stack + [name])
            state[name] = 2

        for node in self.nodes:
            visit(node.name, [])

    def order(self) -> list[NodeSpec]:
        self.validate()
        by_name = {node.name: node for node in self.nodes}
        seen: set[str] = set()
        ordered: list[NodeSpec] = []

        def visit(node: NodeSpec) -> None:
            if node.name in seen:
                return
            seen.add(node.name)
            for dep in node.deps:
                visit(by_name[dep])
            ordered.append(node)

        for node in self.nodes:
            visit(node)
        return ordered

    @property
    def digest(self) -> str:
        return _digest({"nodes": [node.as_dict() for node in self.order()]})


@dataclass
class Tool:
    name: str
    handler: Callable[["NodeContext"], Any]
    capabilities: tuple[str, ...] = ()


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, name: str, handler: Callable[["NodeContext"], Any], *,
                 capabilities: tuple[str, ...] = ()) -> None:
        if name in self._tools:
            raise ValueError(f"工具重名：{name}")
        self._tools[name] = Tool(name, handler, tuple(capabilities))

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError:
            raise KeyError(f"未注册的工具：{name}") from None

    def capabilities(self, name: str) -> tuple[str, ...]:
        return self.get(name).capabilities


@dataclass
class NodeContext:
    node: NodeSpec
    inputs: dict[str, Any]
    deps: dict[str, Any]
    cancel: Callable[[], bool]
    progress: Callable[[dict], None] | None = None

    def cancelled(self) -> bool:
        return bool(self.cancel())


@dataclass
class RunOutcome:
    run_id: str
    status: str
    outputs: dict[str, Any]
    nodes: dict[str, dict]
    error: str | None = None


class RuntimeStore:
    """运行时状态库：图、节点检查点、幂等记录与写者租约。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS runtime_runs (
                  run_id TEXT PRIMARY KEY, graph_digest TEXT NOT NULL,
                  input_digest TEXT NOT NULL, graph_json TEXT NOT NULL,
                  inputs_json TEXT NOT NULL, status TEXT NOT NULL,
                  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runtime_nodes (
                  run_id TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL,
                  attempts INTEGER NOT NULL DEFAULT 0, inputs TEXT NOT NULL DEFAULT '{}',
                  output TEXT, error TEXT, error_code TEXT,
                  started_at TEXT, finished_at TEXT, PRIMARY KEY(run_id, name)
                );
                CREATE TABLE IF NOT EXISTS runtime_tool_calls (
                  idempotency_key TEXT PRIMARY KEY, run_id TEXT NOT NULL,
                  node TEXT NOT NULL, output TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runtime_leases (
                  run_id TEXT PRIMARY KEY, owner TEXT NOT NULL, expires_at REAL NOT NULL
                );
                """
            )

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

    def create_run(self, run_id: str, graph: TaskGraph, inputs: dict[str, Any]) -> None:
        with self._conn() as db:
            db.execute(
                "INSERT INTO runtime_runs VALUES(?,?,?,?,?,?,?,?)",
                (run_id, graph.digest, _digest(inputs),
                 json.dumps(graph.as_dict(), ensure_ascii=False),
                 json.dumps(inputs, ensure_ascii=False, default=str),
                 "pending", _now(), _now()),
            )
            for node in graph.order():
                db.execute(
                    "INSERT INTO runtime_nodes(run_id, name, status, attempts, inputs) "
                    "VALUES(?,?,?,?,?)",
                    (run_id, node.name, "pending", 0,
                     json.dumps(node.inputs, ensure_ascii=False, default=str)),
                )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._conn() as db:
            row = db.execute(
                "SELECT * FROM runtime_runs WHERE run_id=?", (run_id,)).fetchone()
        return dict(row) if row is not None else None

    def set_run_status(self, run_id: str, status: str) -> None:
        with self._conn() as db:
            db.execute(
                "UPDATE runtime_runs SET status=?, updated_at=? WHERE run_id=?",
                (status, _now(), run_id),
            )

    def node_states(self, run_id: str) -> dict[str, dict]:
        with self._conn() as db:
            rows = db.execute(
                "SELECT * FROM runtime_nodes WHERE run_id=?", (run_id,)).fetchall()
        states: dict[str, dict] = {}
        for row in rows:
            state = dict(row)
            state["inputs"] = json.loads(state.get("inputs") or "{}")
            states[state["name"]] = state
        return states

    def mark_node(self, run_id: str, name: str, status: str, *,
                  output: str | None = None, error: str | None = None,
                  error_code: str | None = None, bump_attempts: bool = False) -> None:
        with self._conn() as db:
            now = _now()
            db.execute(
                "UPDATE runtime_nodes SET status=?, output=COALESCE(?, output), "
                "error=?, error_code=?, attempts=attempts+?, "
                "started_at=CASE WHEN ?='running' THEN ? ELSE started_at END, "
                "finished_at=CASE WHEN ? IN ('succeeded','failed') THEN ? ELSE finished_at END "
                "WHERE run_id=? AND name=?",
                (status, output, error, error_code, 1 if bump_attempts else 0,
                 status, now, status, now, run_id, name),
            )

    def record_tool_call(self, key: str, run_id: str, node: str, output: str) -> None:
        with self._conn() as db:
            db.execute(
                "INSERT OR REPLACE INTO runtime_tool_calls VALUES(?,?,?,?,?)",
                (key, run_id, node, output, _now()),
            )

    def tool_call(self, key: str) -> dict[str, Any] | None:
        with self._conn() as db:
            row = db.execute(
                "SELECT * FROM runtime_tool_calls WHERE idempotency_key=?", (key,)).fetchone()
        return dict(row) if row is not None else None

    def acquire_lease(self, run_id: str, owner: str, ttl: float,
                      takeover: bool = False) -> bool:
        now = time.time()
        with self._conn() as db:
            cursor = db.execute(
                "INSERT INTO runtime_leases(run_id, owner, expires_at) VALUES(?,?,?) "
                "ON CONFLICT(run_id) DO UPDATE SET owner=excluded.owner, "
                "expires_at=excluded.expires_at "
                "WHERE runtime_leases.owner=excluded.owner "
                "OR runtime_leases.expires_at<=? OR ?=1",
                (run_id, owner, now + float(ttl), now, 1 if takeover else 0),
            )
            return cursor.rowcount > 0

    def release_lease(self, run_id: str, owner: str) -> None:
        with self._conn() as db:
            db.execute("DELETE FROM runtime_leases WHERE run_id=? AND owner=?",
                       (run_id, owner))

    def list_runs(self, limit: int = 20) -> list[dict]:
        with self._conn() as db:
            rows = db.execute(
                "SELECT * FROM runtime_runs ORDER BY created_at DESC LIMIT ?",
                (int(limit),)).fetchall()
        return [dict(row) for row in rows]


class AgentRuntime:
    """按任务图执行；节点完成即落盘，可续跑、可取消、只允许一个写者。"""

    def __init__(self, store: RuntimeStore, registry: ToolRegistry, *,
                 capabilities: tuple[str, ...] = (), owner: str | None = None,
                 lease_ttl: float = 300.0) -> None:
        self.store = store
        self.registry = registry
        self.capabilities = frozenset(capabilities)
        self.owner = owner or f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self.lease_ttl = float(lease_ttl)

    def start(self, graph: TaskGraph, inputs: dict[str, Any]) -> str:
        graph.validate()
        run_id = uuid.uuid4().hex
        self.store.create_run(run_id, graph, inputs)
        return run_id

    def resume(self, run_id: str, *, graph: TaskGraph | None = None,
               inputs: dict[str, Any] | None = None) -> str:
        run = self.store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        if graph is not None:
            graph.validate()
            if graph.digest != run["graph_digest"]:
                raise DigestDrift("任务图摘要已变，拒绝用旧检查点继续")
        if inputs is not None and _digest(inputs) != run["input_digest"]:
            raise DigestDrift("输入摘要已变，拒绝用旧检查点继续")
        return run_id

    def run(self, run_id: str, *, cancel: Callable[[], bool] | None = None,
            progress: Callable[[dict], None] | None = None,
            takeover: bool = False) -> RunOutcome:
        run = self.store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        if not self.store.acquire_lease(run_id, self.owner, self.lease_ttl, takeover=takeover):
            raise WriterBusy("这个任务已有写者在跑")
        cancelled = cancel or (lambda: False)
        try:
            graph = TaskGraph.from_json(run["graph_json"])
            run_inputs = json.loads(run["inputs_json"])
            states = self.store.node_states(run_id)
            outputs: dict[str, Any] = {}
            for node in graph.order():
                state = states.get(node.name) or {}
                if state.get("status") == "succeeded":
                    outputs[node.name] = json.loads(state["output"]) if state.get("output") else None
                    continue
                if cancelled():
                    self.store.set_run_status(run_id, "cancelled")
                    return RunOutcome(run_id, "cancelled", outputs,
                                      self.store.node_states(run_id))
                if node.idempotency_key:
                    prior = self.store.tool_call(node.idempotency_key)
                    if prior is not None:
                        payload = prior["output"]
                        self.store.mark_node(run_id, node.name, "succeeded", output=payload)
                        outputs[node.name] = json.loads(payload)
                        continue
                try:
                    tool = self.registry.get(node.tool)
                except KeyError:
                    self.store.mark_node(run_id, node.name, "failed",
                                         error=f"未注册的工具：{node.tool}",
                                         error_code="tool_not_registered")
                    self.store.set_run_status(run_id, "failed")
                    raise NodeFailed(node.name, "tool_not_registered",
                                     f"未注册的工具：{node.tool}") from None
                missing = [name for name in tool.capabilities if name not in self.capabilities]
                if missing:
                    self.store.mark_node(run_id, node.name, "failed",
                                         error=f"缺少能力：{missing}",
                                         error_code="capability_denied")
                    self.store.set_run_status(run_id, "failed")
                    raise NodeFailed(node.name, "capability_denied", f"缺少能力：{missing}")
                self.store.mark_node(run_id, node.name, "running", bump_attempts=True)
                if progress is not None:
                    progress({"type": "runtime_node", "node": node.name, "status": "running"})
                ctx = NodeContext(node=node, inputs={**run_inputs, **node.inputs},
                                  deps=dict(outputs), cancel=cancelled, progress=progress)
                try:
                    result = tool.handler(ctx)
                except NodeFailed as exc:
                    self.store.mark_node(run_id, node.name, "failed",
                                         error=str(exc), error_code=exc.code)
                    self.store.set_run_status(run_id, "failed")
                    raise
                except Exception as exc:  # noqa: BLE001 - 失败必须显式落盘，不能吞
                    self.store.mark_node(run_id, node.name, "failed",
                                         error=type(exc).__name__, error_code="handler_error")
                    self.store.set_run_status(run_id, "failed")
                    raise NodeFailed(node.name, "handler_error", type(exc).__name__) from exc
                try:
                    payload = json.dumps(result, ensure_ascii=False)
                except (TypeError, ValueError) as exc:
                    self.store.mark_node(run_id, node.name, "failed",
                                         error="节点输出无法 JSON 序列化",
                                         error_code="output_not_serializable")
                    self.store.set_run_status(run_id, "failed")
                    raise NodeFailed(node.name, "output_not_serializable",
                                     "节点输出无法 JSON 序列化") from exc
                self.store.mark_node(run_id, node.name, "succeeded", output=payload)
                if node.idempotency_key:
                    self.store.record_tool_call(node.idempotency_key, run_id, node.name, payload)
                outputs[node.name] = json.loads(payload)
                if not self.store.acquire_lease(run_id, self.owner, self.lease_ttl):
                    raise WriterBusy("租约已被其他写者接管")
                if progress is not None:
                    progress({"type": "runtime_node", "node": node.name, "status": "succeeded"})
            self.store.set_run_status(run_id, "succeeded")
            return RunOutcome(run_id, "succeeded", outputs, self.store.node_states(run_id))
        finally:
            self.store.release_lease(run_id, self.owner)

    def status(self, run_id: str) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        return {"run": run, "nodes": self.store.node_states(run_id)}
