"""安装元数据与真实 wheel 内容审计的红绿回归。"""
from __future__ import annotations

import pathlib
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _package_auditor():
    try:
        from tools import check_package
    except ImportError as exc:
        raise AssertionError("package auditor is not implemented") from None
    return check_package


def _write_project(root: pathlib.Path, dependency: str = "gradio==6.31.0") -> None:
    (root / "requirements.txt").write_text(
        "gradio==6.31.0\nplaywright==1.64.1\nfastapi==0.162.0\nuvicorn==0.54.0\n",
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        "[project]\n"
        "name = \"playtest-agent\"\n"
        "version = \"0.1.0\"\n"
        "requires-python = \">=3.10\"\n"
        "dependencies = [\n"
        f"  \"{dependency}\",\n"
        "  \"playwright==1.64.1\",\n"
        "  \"fastapi==0.162.0\",\n"
        "  \"uvicorn==0.54.0\",\n"
        "]\n\n"
        "[tool.setuptools]\n"
        "packages = [\"playtest\", \"probe\"]\n\n"
        "[tool.setuptools.package-data]\n"
        "probe = [\"*.js\"]\n",
        encoding="utf-8",
    )
    probe = root / "probe"
    probe.mkdir()
    for name in ("virtual_clock.js", "seeded_random.js", "probe.js"):
        (probe / name).write_text("// fixture\n", encoding="utf-8")


def test_dependency_drift_is_rejected() -> None:
    auditor = _package_auditor()
    with tempfile.TemporaryDirectory() as directory:
        root = pathlib.Path(directory)
        _write_project(root, "gradio>=4.0")
        errors = auditor.audit_repository(root)
        assert any("gradio" in error and "dependencies" in error for error in errors), errors


def test_missing_probe_source_is_rejected() -> None:
    auditor = _package_auditor()
    with tempfile.TemporaryDirectory() as directory:
        root = pathlib.Path(directory)
        _write_project(root)
        (root / "probe" / "probe.js").unlink()
        errors = auditor.audit_repository(root)
        assert any("probe/probe.js" in error for error in errors), errors


def test_repository_without_runtime_tools_package_is_rejected() -> None:
    auditor = _package_auditor()
    with tempfile.TemporaryDirectory() as directory:
        root = pathlib.Path(directory)
        _write_project(root)
        errors = auditor.audit_repository(root)
        assert any("tools" in error and "packages" in error for error in errors), errors


def test_wheel_without_health_dependency_is_rejected() -> None:
    auditor = _package_auditor()
    with tempfile.TemporaryDirectory() as directory:
        wheel = pathlib.Path(directory) / "missing-tools.whl"
        with zipfile.ZipFile(wheel, "w") as archive:
            archive.writestr("playtest/env.py", "PROBE_DIR = 'probe'\n")
            archive.writestr("playtest/cli.py", "def main(): pass\n")
            for name in ("virtual_clock.js", "seeded_random.js", "probe.js"):
                archive.writestr(f"probe/{name}", "// fixture\n")
        errors = auditor.audit_wheel(wheel)
        assert any("tools/certify.py" in error for error in errors), errors


def test_wheel_without_probe_assets_is_rejected() -> None:
    auditor = _package_auditor()
    with tempfile.TemporaryDirectory() as directory:
        wheel = pathlib.Path(directory) / "broken.whl"
        with zipfile.ZipFile(wheel, "w") as archive:
            archive.writestr("playtest/env.py", "PROBE_DIR = 'probe'\n")
        errors = auditor.audit_wheel(wheel)
        assert any("probe/virtual_clock.js" in error for error in errors), errors
        assert any("probe/seeded_random.js" in error for error in errors), errors
        assert any("probe/probe.js" in error for error in errors), errors


def test_wheel_without_health_module_is_rejected() -> None:
    auditor = _package_auditor()
    with tempfile.TemporaryDirectory() as directory:
        wheel = pathlib.Path(directory) / "missing-health.whl"
        with zipfile.ZipFile(wheel, "w") as archive:
            archive.writestr("playtest/env.py", "PROBE_DIR = 'probe'\n")
            archive.writestr("playtest/cli.py", "def main(): pass\n")
            archive.writestr("tools/certify.py", "def source_digest(root): return 'fixture'\n")
            for name in ("virtual_clock.js", "seeded_random.js", "probe.js"):
                archive.writestr(f"probe/{name}", "// fixture\n")
        errors = auditor.audit_wheel(wheel)
        assert any("playtest/health.py" in error for error in errors), errors


def test_complete_wheel_passes_without_secret_files() -> None:
    auditor = _package_auditor()
    with tempfile.TemporaryDirectory() as directory:
        wheel = pathlib.Path(directory) / "complete.whl"
        with zipfile.ZipFile(wheel, "w") as archive:
            archive.writestr("playtest/env.py", "PROBE_DIR = 'probe'\n")
            archive.writestr("playtest/cli.py", "def main(): pass\n")
            archive.writestr("playtest/health.py", "def health_payload(): return {}\n")
            archive.writestr("tools/certify.py", "def source_digest(root): return 'fixture'\n")
            for name in ("virtual_clock.js", "seeded_random.js", "probe.js"):
                archive.writestr(f"probe/{name}", "// fixture\n")
        assert auditor.audit_wheel(wheel) == []


def test_wheel_secret_file_is_rejected() -> None:
    auditor = _package_auditor()
    with tempfile.TemporaryDirectory() as directory:
        wheel = pathlib.Path(directory) / "leaky.whl"
        with zipfile.ZipFile(wheel, "w") as archive:
            archive.writestr("playtest/env.py", "")
            archive.writestr(".playtest.env", "DO_NOT_READ\n")
            for name in ("virtual_clock.js", "seeded_random.js", "probe.js"):
                archive.writestr(f"probe/{name}", "// fixture\n")
        errors = auditor.audit_wheel(wheel)
        assert any("credential" in error.lower() or ".env" in error for error in errors), errors


def test_candidate_repository_is_installable() -> None:
    auditor = _package_auditor()
    assert auditor.audit_repository(ROOT) == []


def main() -> int:
    tests = (
        test_dependency_drift_is_rejected,
        test_missing_probe_source_is_rejected,
        test_repository_without_runtime_tools_package_is_rejected,
        test_wheel_without_health_dependency_is_rejected,
        test_wheel_without_probe_assets_is_rejected,
        test_wheel_without_health_module_is_rejected,
        test_complete_wheel_passes_without_secret_files,
        test_wheel_secret_file_is_rejected,
        test_candidate_repository_is_installable,
    )
    failed = 0
    for test in tests:
        try:
            test()
        except Exception as exc:
            failed += 1
            print(f"FAIL {test.__name__}: {type(exc).__name__}: {exc}")
        else:
            print(f"PASS {test.__name__}")
    print(f"m16_package: {'PASS' if not failed else 'FAIL'} {len(tests) - failed}/{len(tests)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
