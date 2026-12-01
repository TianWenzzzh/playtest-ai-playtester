"""健康检查与公开端点的红绿回归。"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app import create_app
from playtest.health import health_payload
from playtest.llm import LLMConfig
from playtest.runs import RunStore
from playtest.ui import WORK, _MOBILE_HEAD
from tools.certify import source_digest
from tools.public_smoke import anonymous_public_url, redacted, run_smoke


EXPECTED_KEYS = {"status", "digest", "model", "runs"}


def test_health_payload_is_minimal_and_counts_runs() -> None:
    with tempfile.TemporaryDirectory(prefix="playtest-health-") as directory:
        base = pathlib.Path(directory)
        source = base / "source"
        source.mkdir()
        (source / "module.py").write_text("value = 1\n", encoding="utf-8")
        store = RunStore(base / "runs.sqlite3")
        store.create("clicker-quest", 1)
        store.create("blocky-jump", 2)
        assert store.count() == 2

        configured = LLMConfig(
            base_url="http://inference.invalid/v1",
            api_key="health-redaction-canary",
            model="test-model",
        )
        payload = health_payload(root=source, store=store, config=configured)
        assert set(payload) == EXPECTED_KEYS
        assert payload["status"] == "ok"
        assert payload["digest"] == source_digest(source)
        assert payload["model"] == "configured"
        assert payload["runs"] == 2
        assert "health-redaction-canary" not in json.dumps(payload)
        assert "api_key" not in json.dumps(payload).lower()

        degraded = health_payload(root=source, store=store, config=LLMConfig())
        assert degraded["model"] == "degraded"
        assert degraded["runs"] == 2


def test_health_endpoint_and_gradio_mount() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/healthz")
        assert response.status_code == 200
        payload = response.json()
        assert set(payload) == EXPECTED_KEYS
        assert payload["status"] == "ok"
        assert re.fullmatch(r"[0-9a-f]{64}", payload["digest"])
        assert payload["digest"] == source_digest(ROOT)
        assert payload["model"] in {"configured", "degraded"}
        assert isinstance(payload["runs"], int) and payload["runs"] >= 0
        assert "api_key" not in response.text.lower()
        assert client.get("/").status_code == 200
        assert client.get("/gradio_api/file=/etc/passwd").status_code == 403


def test_download_guard_allows_issue_exports_but_not_private_work_files() -> None:
    exports = WORK / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="download-export-", dir=exports) as exported, \
            tempfile.TemporaryDirectory(prefix="download-private-", dir=WORK) as private:
        issue = pathlib.Path(exported) / "issue.md"
        issue.write_text("本地 Issue 草稿", encoding="utf-8")
        canary = pathlib.Path(private) / "private.txt"
        canary.write_text("不可下载", encoding="utf-8")
        with TestClient(create_app()) as client:
            response = client.get("/gradio_api/file=" + quote(issue.as_posix(), safe="/:"))
            assert response.status_code == 200, response.text
            assert response.text == "本地 Issue 草稿"
            denied = client.get("/gradio_api/file=" + quote(canary.as_posix(), safe="/:"))
            assert denied.status_code == 403, denied.text
            assert client.get("/gradio_api/file=/etc/passwd").status_code == 403


def test_production_homepage_injects_mobile_and_print_head() -> None:
    application = create_app()
    mounts = [
        route for route in application.routes
        if hasattr(route, "app") and hasattr(route.app, "get_blocks")
    ]
    assert len(mounts) == 1
    assert mounts[0].app.get_blocks().head == _MOBILE_HEAD
    with TestClient(application) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "playtest:appearance" in response.text
        assert ".block.stage.hide-container" in response.text


def test_public_bind_is_rejected_off_linux() -> None:
    if sys.platform == "linux":
        return
    try:
        create_app(server_name="0.0.0.0")
    except ValueError:
        return
    raise AssertionError("non-Linux public bind must be rejected")


def _smoke_server(payload: dict, original_status: int = 403, pack_status: int = 200):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.partition("?")[0]
            if path == "/healthz":
                status, body = 200, json.dumps(payload).encode("utf-8")
            elif path == "/original":
                status, body = original_status, b"original"
            elif path == "/pack":
                status, body = pack_status, b"{}"
            else:
                status, body = 200, b"PlayTest"
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def test_public_smoke_checks_real_statuses_and_redacts_urls() -> None:
    payload = {
        "status": "ok",
        "digest": "a" * 64,
        "model": "degraded",
        "runs": 0,
    }
    server, thread = _smoke_server(payload)
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        report = run_smoke(
            base,
            base + "/original?token=smoke-secret-canary",
            base + "/pack",
            require_public=False,
        )
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
    assert report["ok"] is True
    assert [row["ok"] for row in report["checks"]] == [True] * 5
    assert "smoke-secret-canary" not in json.dumps(report)
    assert report["health"]["model"] == "degraded"
    assert anonymous_public_url("https://example.com/app") is True
    assert anonymous_public_url("http://127.0.0.1/app") is False
    assert anonymous_public_url("https://user:pass@example.com/app") is False
    assert "smoke-secret-canary" not in redacted(base + "/original?token=smoke-secret-canary")


def test_public_smoke_fails_on_original_200_or_pack_403() -> None:
    payload = {"status": "ok", "digest": "b" * 64, "model": "configured", "runs": 1}
    for original_status, pack_status in ((200, 200), (403, 403)):
        server, thread = _smoke_server(payload, original_status, pack_status)
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            report = run_smoke(base, base + "/original", base + "/pack", require_public=False)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        assert report["ok"] is False
        assert any(not row["ok"] for row in report["checks"])


def test_release_public_health_contract() -> None:
    from tests import release_public

    original_results = release_public.RESULTS
    release_public.RESULTS = []
    payload = {"status": "ok", "digest": "a" * 64, "model": "degraded", "runs": 0}
    server, thread = _smoke_server(payload)
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        assert release_public.verify_public_health(base, "normal", "a" * 64) is True
        assert all(row["ok"] for row in release_public.RESULTS)

        release_public.RESULTS = []
        assert release_public.verify_public_health(
            base, "model-disabled", "a" * 64, expected_model="degraded",
        ) is True
        assert all(row["ok"] for row in release_public.RESULTS)

        release_public.RESULTS = []
        assert release_public.verify_public_health(
            base, "model-disabled", "a" * 64, expected_model="degraded",
        ) is True

        configured = dict(payload, model="configured")
        configured_server, configured_thread = _smoke_server(configured)
        configured_base = f"http://127.0.0.1:{configured_server.server_port}"
        try:
            release_public.RESULTS = []
            assert release_public.verify_public_health(
                configured_base, "model-disabled", "a" * 64, expected_model="degraded",
            ) is False
            assert any(not row["ok"] for row in release_public.RESULTS)
        finally:
            configured_server.shutdown()
            configured_thread.join(timeout=5)
            configured_server.server_close()

        release_public.RESULTS = []
        assert release_public.verify_public_health(base, "normal", "b" * 64) is False
        assert any(not row["ok"] for row in release_public.RESULTS)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        release_public.RESULTS = original_results


def main() -> int:
    tests = (
        test_health_payload_is_minimal_and_counts_runs,
        test_health_endpoint_and_gradio_mount,
        test_download_guard_allows_issue_exports_but_not_private_work_files,
        test_production_homepage_injects_mobile_and_print_head,
        test_public_bind_is_rejected_off_linux,
        test_public_smoke_checks_real_statuses_and_redacts_urls,
        test_public_smoke_fails_on_original_200_or_pack_403,
        test_release_public_health_contract,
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
    print(f"m15_health: {'PASS' if not failed else 'FAIL'} {len(tests) - failed}/{len(tests)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
