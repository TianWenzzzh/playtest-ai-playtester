"""检查公开文档、社区入口、本地链接与候选证据摘要。"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from urllib.parse import unquote, urlsplit

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.certify import source_digest

IGNORED_PARTS = {".git", ".venv", ".superpowers", "out", "evidence", "dist", "build", "__pycache__"}
REQUIRED_FILES = (
    "README.md",
    "CONTRIBUTING.md",
    "CHANGELOG.md",
    "SECURITY.md",
    "CODE_OF_CONDUCT.md",
    "docs/architecture.md",
    "docs/handnote.md",
    "docs/integrate-in-20-lines.md",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/feature_request.yml",
)
STALE_MARKERS = (
    "尚未完成目标 Linux",
    "release_ui 43/43",
    "release_ui：43/43",
    "fast 17/17",
    "414 个文件",
    "339 个改动文件",
    "414/414",
)


def markdown_files(root: pathlib.Path) -> list[pathlib.Path]:
    files = []
    for path in root.rglob("*.md"):
        rel = path.relative_to(root)
        if set(rel.parts) & IGNORED_PARTS:
            continue
        files.append(path)
    return sorted(files)


def strip_code(text: str) -> str:
    lines: list[str] = []
    fence_char: str | None = None
    fence_length = 0
    for line in text.splitlines(keepends=True):
        match = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence_char is None:
            if match:
                fence_char = match.group(1)[0]
                fence_length = len(match.group(1))
                lines.append("\n" if line.endswith("\n") else "")
            else:
                lines.append(line)
        else:
            if match and match.group(1)[0] == fence_char and len(match.group(1)) >= fence_length:
                fence_char = None
                fence_length = 0
            lines.append("\n" if line.endswith("\n") else "")
    stripped = "".join(lines)
    return re.sub(r"(`+).*?\1", lambda m: " " * len(m.group(0)), stripped, flags=re.DOTALL)


def _targets(text: str) -> list[str]:
    targets = re.findall(r"\[[^\]]*\]\(\s*(<[^>]+>|[^\s)]+)", text)
    targets.extend(re.findall(r"^\s{0,3}\[[^\]]+\]:\s*(<[^>]+>|[^\s]+)", text, re.MULTILINE))
    return [target[1:-1] if target.startswith("<") else target for target in targets]


def _is_local(target: str) -> bool:
    if not target or target.startswith("#"):
        return False
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc:
        return False
    return True


def missing_local_links(root: pathlib.Path) -> list[tuple[pathlib.Path, str]]:
    missing: list[tuple[pathlib.Path, str]] = []
    for path in markdown_files(root):
        text = strip_code(path.read_text(encoding="utf-8"))
        for target in _targets(text):
            if not _is_local(target):
                continue
            parsed = urlsplit(target)
            relative = unquote(parsed.path)
            if not relative:
                continue
            destination = root / relative.lstrip("/") if relative.startswith("/") else path.parent / relative
            if not destination.exists():
                missing.append((path, target))
    return missing


def stale_claims(root: pathlib.Path) -> list[tuple[pathlib.Path, str]]:
    findings: list[tuple[pathlib.Path, str]] = []
    for path in markdown_files(root):
        rel_parts = set(path.relative_to(root).parts)
        if ".superpowers" in rel_parts or "plans" in rel_parts or "specs" in rel_parts:
            continue
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for marker in STALE_MARKERS:
                if marker in line:
                    findings.append((path, f"line {line_number}: {marker}"))
    return findings


def audit_architecture(root: pathlib.Path) -> list[str]:
    path = root / "docs" / "architecture.md"
    if not path.is_file():
        return ["missing docs/architecture.md"]
    errors: list[str] = []
    text = path.read_text(encoding="utf-8")
    for referenced in re.findall(r"`([^`]+\.(?:py|js|md|toml|yml|yaml))`", text):
        if not (root / referenced).is_file():
            errors.append(f"architecture references missing path {referenced}")
    if "```mermaid" not in text:
        errors.append("architecture must include a Mermaid main flow")
    return errors


def audit_evidence_digest(root: pathlib.Path, evidence: pathlib.Path) -> list[str]:
    try:
        payload = json.loads(evidence.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"cannot read release evidence: {exc}"]
    recorded = payload.get("source_sha256") or payload.get("source", {}).get("sha256")
    if not recorded:
        return ["release evidence has no source_sha256"]
    current = source_digest(root)
    if recorded != current:
        return [f"release evidence source_sha256 differs: evidence={recorded} current={current}"]
    return []


def audit_docs(root: pathlib.Path, evidence: pathlib.Path | None = None) -> list[str]:
    errors: list[str] = []
    for relative in REQUIRED_FILES:
        path = root / relative
        if not path.is_file():
            errors.append(f"missing required file {relative}")
        elif not path.read_text(encoding="utf-8").strip():
            errors.append(f"empty required file {relative}")
    for path, target in missing_local_links(root):
        errors.append(f"missing local link {path.relative_to(root).as_posix()} -> {target}")
    for path, detail in stale_claims(root):
        errors.append(f"stale public claim {path.relative_to(root).as_posix()}: {detail}")
    errors.extend(audit_architecture(root))
    if evidence is not None:
        errors.extend(audit_evidence_digest(root, evidence))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check PlayTest public documentation")
    parser.add_argument("root", nargs="?", type=pathlib.Path, default=ROOT)
    parser.add_argument("--evidence", type=pathlib.Path)
    args = parser.parse_args(argv)
    errors = audit_docs(args.root, args.evidence)
    if errors:
        for error in errors:
            print(f"FAIL {error}")
        print(f"docs gate: FAIL {len(errors)}")
        return 1
    print(f"docs gate: PASS markdown={len(markdown_files(args.root))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
