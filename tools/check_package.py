"""核对部署依赖真源，并审计真实 wheel 的运行时资产与凭据文件。"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys
import tomllib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROBE_ASSETS = ("virtual_clock.js", "seeded_random.js", "probe.js")


def _dependency_map(lines: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)(\[[^]]+\])?\s*(.*)", line)
        if not match:
            raise ValueError(f"invalid dependency: {line}")
        name = re.sub(r"[-_.]+", "-", match.group(1).lower())
        result[name] = f"{match.group(1)}{match.group(2) or ''}{match.group(3)}"
    return result


def audit_repository(root: pathlib.Path) -> list[str]:
    errors: list[str] = []
    requirements_path = root / "requirements.txt"
    pyproject_path = root / "pyproject.toml"
    if not requirements_path.is_file():
        return ["missing requirements.txt"]
    if not pyproject_path.is_file():
        return ["missing pyproject.toml"]

    try:
        pinned = _dependency_map(requirements_path.read_text(encoding="utf-8").splitlines())
        project = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        declared = _dependency_map(project.get("project", {}).get("dependencies", []))
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        return [f"cannot parse dependencies: {exc}"]

    if pinned != declared:
        for name in sorted(set(pinned) | set(declared)):
            if pinned.get(name) != declared.get(name):
                errors.append(
                    f"runtime dependencies differ for {name}: "
                    f"requirements={pinned.get(name)!r} pyproject={declared.get(name)!r}"
                )
    if any(not re.search(r"==[^=]", spec) for spec in pinned.values()):
        errors.append("runtime dependencies must use exact == pins")

    setuptools = project.get("tool", {}).get("setuptools", {})
    if "probe" not in setuptools.get("packages", []):
        errors.append("pyproject packages must include probe")
    if "tools" not in setuptools.get("packages", []):
        errors.append("pyproject packages must include tools for playtest.health")
    package_data = setuptools.get("package-data", {}).get("probe", [])
    if "*.js" not in package_data:
        errors.append("pyproject package-data must include probe/*.js")
    for name in PROBE_ASSETS:
        if not (root / "probe" / name).is_file():
            errors.append(f"missing runtime asset probe/{name}")
    return errors


def audit_wheel(wheel: pathlib.Path) -> list[str]:
    errors: list[str] = []
    try:
        with zipfile.ZipFile(wheel) as archive:
            names = set(archive.namelist())
    except (OSError, zipfile.BadZipFile) as exc:
        return [f"cannot read wheel {wheel.name}: {exc}"]

    for name in ("playtest/env.py", "playtest/cli.py", "playtest/health.py", "tools/certify.py"):
        if name not in names:
            errors.append(f"wheel missing {name}")
    for name in PROBE_ASSETS:
        if f"probe/{name}" not in names:
            errors.append(f"wheel missing probe/{name}")
    for name in sorted(names):
        base = pathlib.PurePosixPath(name).name.lower()
        if base == ".env" or base.startswith(".env.") or base.endswith(".env"):
            if base != ".env.example":
                errors.append(f"wheel contains credential-like file {name}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit PlayTest install metadata and wheels")
    parser.add_argument("root", nargs="?", type=pathlib.Path, default=ROOT)
    parser.add_argument("--wheel", action="append", type=pathlib.Path, default=[])
    args = parser.parse_args(argv)
    errors = audit_repository(args.root)
    for wheel in args.wheel:
        errors.extend(audit_wheel(wheel))
    if errors:
        for error in errors:
            print(f"FAIL {error}")
        print(f"package audit: FAIL {len(errors)}")
        return 1
    print(f"package audit: PASS wheels={len(args.wheel)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
