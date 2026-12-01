"""模型客户端：只认 OpenAI 兼容接口，配置全走环境变量。

写这个模块时机器上没有任何可用推理端点，所以这里刻意不做的事：
  · 不硬编码 key、不内置任何默认 token；
  · 不在没有端点时假装调用成功；
  · 不把"用了大模型"当成主张 —— 拿不到读数就标 unavailable，让基准表如实缺一列。

后端优先级：
  1) PLAYTEST_BASE_URL / PLAYTEST_API_KEY  —— 通用 OpenAI 兼容（DGX Spark 上的 SGLang 走这条）
  2) MODELSCOPE_API_TOKEN                  —— 魔搭 API Inference（创空间那边唯一能实时调的通道）
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

MODELSCOPE_BASE = "https://api-inference.modelscope.cn/v1"


@dataclass
class LLMConfig:
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    temperature: float = 0.2
    max_tokens: int = 400
    timeout_s: float = 30.0

    @classmethod
    def from_env(cls) -> "LLMConfig":
        key = os.environ.get("PLAYTEST_API_KEY") or os.environ.get("MODELSCOPE_API_TOKEN", "")
        base = os.environ.get("PLAYTEST_BASE_URL", "")
        if not base and key and not os.environ.get("PLAYTEST_API_KEY"):
            base = MODELSCOPE_BASE
        # 默认须是魔搭 API Inference 现役 ID；Spark 本地 serving 另设 PLAYTEST_MODEL，不用此默认。
        # proposer 的大 prompt 在共享端点上实测 >30s，默认放宽到 90s；Spark/本地可用 PLAYTEST_LLM_TIMEOUT 覆盖。
        return cls(
            base_url=base.rstrip("/"),
            api_key=key,
            model=os.environ.get("PLAYTEST_MODEL", "Qwen/Qwen3.5-35B-A3B"),
            temperature=float(os.environ.get("PLAYTEST_TEMP", "0.2")),
            max_tokens=int(os.environ.get("PLAYTEST_MAX_TOKENS", "400")),
            timeout_s=float(os.environ.get("PLAYTEST_LLM_TIMEOUT", "90")),
        )

    def available(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    def reason_unavailable(self) -> str:
        miss = [n for n, v in (("base_url", self.base_url), ("api_key", self.api_key), ("model", self.model)) if not v]
        return "缺少配置: " + ",".join(miss) if miss else "ok"


@dataclass
class CallStat:
    calls: int = 0
    failures: int = 0
    total_ms: int = 0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    cancelled_inflight: int = 0
    last_error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "failures": self.failures,
            "avg_ms": round(self.total_ms / self.calls) if self.calls else 0,
            "prompt_tokens": self.total_prompt_tokens,
            "completion_tokens": self.total_completion_tokens,
            "cancelled_inflight": self.cancelled_inflight,
            "last_error": self.last_error,
        }


_REQUEST_SLOT = threading.Lock()
_STAT_LOCK = threading.Lock()


def _reported_usage(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    usage = {
        key: raw[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        if type(raw.get(key)) is int and raw[key] >= 0
    }
    if "total_tokens" not in usage and {"prompt_tokens", "completion_tokens"} <= usage.keys():
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
    return usage


class LLMClient:
    def __init__(self, config: LLMConfig | None = None) -> None:
        self.cfg = config or LLMConfig.from_env()
        self.stat = CallStat()

    def complete(self, messages: list[dict[str, str]], force_json: bool = False,
                 max_tokens: int | None = None,
                 cancelled: Callable[[], bool] | None = None,
                 usage: dict[str, int] | None = None) -> str | None:
        if cancelled is not None and cancelled():
            self.stat.last_error = "已取消"
            return None
        if not self.cfg.available():
            self.stat.last_error = self.cfg.reason_unavailable()
            return None

        body: dict[str, Any] = {
            "model": self.cfg.model,
            "messages": messages,
            "temperature": self.cfg.temperature,
            "max_tokens": max_tokens if max_tokens is not None else self.cfg.max_tokens,
        }
        if force_json:
            body["response_format"] = {"type": "json_object"}

        req = urllib.request.Request(
            self.cfg.base_url + "/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                # 创空间文档明说后端不得占用 Authorization / X-modelscope-* / X-studio-*，
                # 这里是我们自己出站的请求头，不受该限制；但仍刻意只用标准 Authorization。
                "Authorization": "Bearer " + self.cfg.api_key,
            },
            method="POST",
        )
        outcome: dict[str, Any] = {}
        inflight_cancelled = False

        def request() -> None:
            try:
                with urllib.request.urlopen(req, timeout=self.cfg.timeout_s) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                outcome["content"] = payload["choices"][0]["message"]["content"]
                outcome["usage"] = payload.get("usage") or {}
            except urllib.error.HTTPError as exc:
                outcome["http_error"] = (exc.code, exc.read().decode("utf-8", "replace"))
            except (urllib.error.URLError, ConnectionResetError, ConnectionAbortedError,
                    BrokenPipeError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
                outcome["failure"] = exc
            except Exception as exc:
                outcome["exception"] = exc
            finally:
                try:
                    with _STAT_LOCK:
                        self.stat.total_ms += int((time.time() - t0) * 1000)
                        if "content" in outcome:
                            reported = _reported_usage(outcome.get("usage"))
                            self.stat.total_prompt_tokens += reported.get("prompt_tokens", 0)
                            self.stat.total_completion_tokens += reported.get("completion_tokens", 0)
                        elif not inflight_cancelled:
                            self.stat.failures += 1
                            if "http_error" in outcome:
                                code, detail = outcome["http_error"]
                                self.stat.last_error = f"HTTPError {code}: {detail}"[:200]
                            elif "failure" in outcome:
                                exc = outcome["failure"]
                                self.stat.last_error = f"{type(exc).__name__}: {exc}"[:200]
                            elif "exception" in outcome:
                                exc = outcome["exception"]
                                self.stat.last_error = f"{type(exc).__name__}: {exc}"[:200]
                finally:
                    _REQUEST_SLOT.release()

        t0 = time.time()
        while not _REQUEST_SLOT.acquire(timeout=0.05):
            if cancelled is not None and cancelled():
                self.stat.failures += 1
                self.stat.total_ms += int((time.time() - t0) * 1000)
                self.stat.last_error = "已取消"
                return None
        if cancelled is not None and cancelled():
            _REQUEST_SLOT.release()
            self.stat.failures += 1
            self.stat.total_ms += int((time.time() - t0) * 1000)
            self.stat.last_error = "已取消"
            return None
        worker = threading.Thread(target=request, daemon=True, name="llm-request")
        try:
            worker.start()
        except Exception:
            _REQUEST_SLOT.release()
            raise
        with _STAT_LOCK:
            self.stat.calls += 1
        while worker.is_alive():
            if cancelled is not None and cancelled():
                with _STAT_LOCK:
                    inflight_cancelled = True
                    self.stat.cancelled_inflight += 1
                    self.stat.failures += 1
                    self.stat.last_error = "已取消"
                return None
            worker.join(timeout=0.05)
        if cancelled is not None and cancelled():
            with _STAT_LOCK:
                self.stat.failures += 1
                self.stat.last_error = "已取消"
            return None
        if "exception" in outcome:
            raise outcome["exception"]
        if "http_error" in outcome or "failure" in outcome:
            return None
        if usage is not None:
            reported = _reported_usage(outcome.get("usage"))
            for key in ("prompt_tokens", "completion_tokens"):
                if key in reported:
                    usage[key] = usage.get(key, 0) + reported[key]
            if "total_tokens" in reported:
                usage["total_tokens"] = usage.get("total_tokens", 0) + reported["total_tokens"]
            elif {"prompt_tokens", "completion_tokens"} <= reported.keys():
                usage["total_tokens"] = usage.get("total_tokens", 0) + sum(
                    reported[key] for key in ("prompt_tokens", "completion_tokens"))
        return outcome["content"]


_JSON_RE = re.compile(r"\{.*\}", re.S)
_HTTP_STATUS = re.compile(r"^HTTP(?:Error)?\s+(\d{3})(?::|\s|$)")


def safe_client_error(last_error: Any) -> str:
    match = _HTTP_STATUS.match(str(last_error or ""))
    return f"HTTP {match.group(1)}" if match else "LLMClient"


def parse_json_object(text: str | None) -> dict[str, Any] | None:
    """模型偶尔会把 JSON 包在 ```json 里，或前后带解释。

    容错只做"取第一个花括号块"这一层，不做猜测性修复 —— 猜出来的 action 会污染轨迹。
    """
    if not text:
        return None
    m = _JSON_RE.search(text)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None
