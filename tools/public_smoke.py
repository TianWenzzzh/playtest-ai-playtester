"""匿名公开实例的最小 HTTP 验收，不猜测下载地址，不输出凭据。"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
HEALTH_KEYS = {"status", "digest", "model", "runs"}


def redacted(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{parts.port}" if parts.port else host
        return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except ValueError:
        return "<invalid-url>"


def anonymous_public_url(url: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme not in {"http", "https"} or not host or parts.username or parts.password:
            return False
        if host.lower() == "localhost" or host.lower().endswith(".localhost"):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return True
    except ValueError:
        return False


def fetch(url: str, timeout_s: float = 30.0) -> tuple[int | None, bytes, str]:
    request = urllib.request.Request(url, headers={"User-Agent": "PlayTest-public-smoke/1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.status, response.read(65_536), ""
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(65_536), ""
    except Exception as exc:
        return None, b"", type(exc).__name__


def health_check(base_url: str, timeout_s: float = 30.0) -> tuple[int | None, dict | None, str]:
    status, body, error = fetch(base_url.rstrip("/") + "/healthz", timeout_s)
    if error:
        return status, None, error
    if status != 200:
        return status, None, f"HTTP {status}"
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return status, None, "健康检查不是有效 JSON"
    if not isinstance(payload, dict) or set(payload) != HEALTH_KEYS:
        return status, None, "健康检查字段不符合最小 schema"
    if payload.get("status") != "ok":
        return status, None, "健康检查 status 不是 ok"
    if not isinstance(payload.get("digest"), str) or not re.fullmatch(r"[0-9a-f]{64}", payload["digest"]):
        return status, None, "健康检查 digest 不是 SHA-256"
    if payload.get("model") not in {"configured", "degraded"}:
        return status, None, "模型状态不是 configured/degraded"
    if isinstance(payload.get("runs"), bool) or not isinstance(payload.get("runs"), int) or payload["runs"] < 0:
        return status, None, "运行数不是非负整数"
    return status, payload, ""


def run_smoke(
    base_url: str,
    original_url: str,
    pack_url: str,
    timeout_s: float = 30.0,
    require_public: bool = True,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        checks.append({"label": label, "ok": bool(ok), "detail": detail})

    if require_public:
        invalid = [name for name, url in (
            ("首页", base_url), ("上传原件", original_url), ("复现包", pack_url),
        ) if not anonymous_public_url(url)]
        if invalid:
            check("公开地址匿名且非本机", False, "非法地址类别：" + ",".join(invalid))
            return {"ok": False, "checks": checks, "health": None}

    home_status, _, home_error = fetch(base_url, timeout_s)
    check("公开首页 HTTP 200", home_status == 200, home_error or f"status={home_status}")

    health_status, health, health_error = health_check(base_url, timeout_s)
    check("健康检查 HTTP 200", health_status == 200, health_error or f"status={health_status}")
    check("健康检查 schema 与模型状态有效", health is not None, health_error or f"model={health.get('model')}")

    original_status, _, original_error = fetch(original_url, timeout_s)
    check("上传原件 HTTP 403", original_status == 403, original_error or f"status={original_status}")

    pack_status, _, pack_error = fetch(pack_url, timeout_s)
    check("复现包 HTTP 200", pack_status == 200, pack_error or f"status={pack_status}")

    return {
        "ok": all(row["ok"] for row in checks),
        "checks": checks,
        "health": health,
        "urls": {
            "base": redacted(base_url),
            "original": redacted(original_url),
            "pack": redacted(pack_url),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="公开实例首页")
    parser.add_argument("--original-url", required=True, help="本次运行上传原件的真实下载 URL")
    parser.add_argument("--pack-url", required=True, help="本次运行复现包的真实下载 URL")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    report = run_smoke(args.url, args.original_url, args.pack_url, args.timeout)
    report["checked_at"] = datetime.now(timezone.utc).isoformat()
    output = args.output or ROOT / "out" / "public_smoke" / (
        datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}.json"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for row in report["checks"]:
        print(f"  {'PASS' if row['ok'] else 'FAIL'}  {row['label']}  [{row['detail']}]")
    passed = sum(row["ok"] for row in report["checks"])
    print(f"evidence={output}")
    print(f"public smoke: {'PASS' if report['ok'] else 'FAIL'} {passed}/{len(report['checks'])}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
