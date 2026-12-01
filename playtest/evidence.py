"""源码上下文组织与纯结构化证据核验，不判断建议的主观正确性。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any


@dataclass(frozen=True)
class EvidenceValidation:
    valid: bool
    display: str = ""
    reason: str = ""


def _source_priority(path: str) -> tuple[int, str]:
    p = PurePosixPath(path)
    name = p.stem
    core = ("game_manager", "grid", "tile", "html_actuator", "keyboard_input_manager",
            "local_storage_manager", "application")
    if p.suffix == ".js" and any(c in name for c in core):
        return (0, path)
    if p.suffix == ".js" and "polyfill" in name:
        return (3, path)
    if p.suffix == ".js":
        return (1, path)
    return (2, path)


def source_files(game_dir: Path) -> dict[str, str]:
    """按既有核心文件优先级读取 HTML / JS / CSS，键统一使用正斜杠。"""
    files = [p for p in game_dir.rglob("*")
             if p.is_file() and p.suffix in (".html", ".js", ".css")]
    return {p.relative_to(game_dir).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(files, key=lambda p: _source_priority(p.relative_to(game_dir).as_posix()))}


def _numbered_sources_with_context(sources: dict[str, str], limit: int = 22000
                                   ) -> tuple[str, dict[str, str]]:
    """返回预算内的带行号文本，以及文本中实际显示的源码子集。

    只纳入完整显示的文件块或完整显示的行前缀；部分显示的文件在映射中也只保留
    已显示行，后续未显示文件不进入映射，避免核验器接受模型没看到的源码。
    """
    if limit <= 0:
        return "", {}
    blocks: list[str] = []
    context: dict[str, str] = {}
    used = 0
    for path in sorted(sources, key=_source_priority):
        content = sources[path]
        lines = content.splitlines()
        if not lines:
            continue
        header = f"--- {path} ---"
        numbered = [f"{i}: {line}" for i, line in enumerate(lines, 1)]
        separator = "\n\n" if blocks else ""
        block = header + "\n" + "\n".join(numbered)
        if used + len(separator) + len(block) <= limit:
            blocks.append(block)
            context[path] = content
            used += len(separator) + len(block)
            continue

        remaining = limit - used - len(separator)
        shown: list[str] = []
        for line in numbered:
            addition = len(line) + (1 if shown else len(header) + 1)
            if addition > remaining:
                break
            shown.append(line)
            remaining -= addition
        if shown:
            blocks.append(header + "\n" + "\n".join(shown))
            context[path] = "\n".join(lines[:len(shown)])
            if lines[len(shown) - 1] == "":
                context[path] += "\n"
        break
    return "\n\n".join(blocks), context


def numbered_sources(sources: dict[str, str], limit: int = 22000) -> str:
    return _numbered_sources_with_context(sources, limit)[0]


def _invalid(reason: str) -> EvidenceValidation:
    return EvidenceValidation(False, reason=reason)


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_source(ref: dict[str, Any], sources: dict[str, str]) -> EvidenceValidation:
    path = ref.get("path")
    if (not isinstance(path, str) or path not in sources or path.startswith("/")
            or "\\" in path or ".." in PurePosixPath(path).parts):
        return _invalid("source_not_in_context")
    start, end = ref.get("line_start"), ref.get("line_end")
    lines = sources[path].splitlines()
    if (not _integer(start) or not _integer(end)
            or not 1 <= start <= end <= len(lines)):
        return _invalid("source_bad_range")
    excerpt = ref.get("excerpt")
    if excerpt == "\n".join(lines[start - 1:end]):
        return EvidenceValidation(True, f"{path}:{start}-{end}\n{excerpt}")
    # 行号写错但摘录逐字正确：在模型可见上下文内唯一重定位，避免丢弃可用建议；
    # 多处匹配或找不到仍拒绝，坏范围/越界/未显示行在上方已拒绝，不放宽。
    if isinstance(excerpt, str) and excerpt:
        target = excerpt.split("\n")
        n = len(target)
        hits = [i for i in range(len(lines) - n + 1) if lines[i:i + n] == target]
        if len(hits) == 1:
            s = hits[0] + 1
            return EvidenceValidation(True, f"{path}:{s}-{s + n - 1}\n{excerpt}")
    return _invalid("source_excerpt_mismatch")


def _validate_behavior(ref: dict[str, Any], action_trace: list[dict[str, Any]]) -> EvidenceValidation:
    if not isinstance(action_trace, list) or not action_trace:
        return _invalid("behavior_trace_unavailable")
    start, end = ref.get("start_step"), ref.get("end_step")
    if (not _integer(start) or not _integer(end)
            or not 1 <= start <= end <= len(action_trace)):
        return _invalid("behavior_bad_range")
    relation = ref.get("relation")
    if relation is None or relation == "":
        return _invalid("missing_evidence")
    if relation not in ("unchanged", "changed"):
        return _invalid("unknown_type")

    rows = action_trace[start - 1:end]
    for offset, row in enumerate(rows):
        expected_i = start - 1 + offset
        if (not isinstance(row, dict) or not _integer(row.get("i"))
                or row["i"] != expected_i
                or not isinstance(row.get("hash_before"), str)
                or not isinstance(row.get("hash_after"), str)):
            return _invalid("behavior_discontinuous")
        if offset and row["hash_before"] != rows[offset - 1]["hash_after"]:
            return _invalid("behavior_discontinuous")

    changed = any(row["hash_before"] != row["hash_after"] for row in rows)
    if (relation == "unchanged" and changed) or (relation == "changed" and not changed):
        return _invalid("behavior_relation_mismatch")
    actions = " -> ".join(str(row.get("action", "")) for row in rows)
    display = (f"steps {start}-{end} ({relation}): {actions}; "
               f"{rows[0]['hash_before']} -> {rows[-1]['hash_after']}")
    return EvidenceValidation(True, display)


def validate_evidence(ref: Any, sources: dict[str, str],
                      action_trace: list[dict[str, Any]]) -> EvidenceValidation:
    """核验模型引用是否指向真实可见源码或真实连续动作轨迹。"""
    if not isinstance(ref, dict) or not ref:
        return _invalid("missing_evidence")
    kind = ref.get("type")
    if kind is None or kind == "":
        return _invalid("missing_evidence")
    if kind == "source":
        return _validate_source(ref, sources)
    if kind == "behavior":
        return _validate_behavior(ref, action_trace)
    return _invalid("unknown_type")
