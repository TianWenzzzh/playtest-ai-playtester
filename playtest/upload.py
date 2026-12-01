from __future__ import annotations

import ctypes
import errno
import http.client
import ipaddress
import json
import mimetypes
import os
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from urllib.parse import quote, unquote, urlsplit

HTML_LIMIT = 5_000_000
ZIP_LIMIT = 20_000_000
URL_LIMIT = 2_000_000
ORIGIN = "https://playtest-upload.invalid"
_CREATE_SUSPENDED = 0x00000004
_WORKER_ENV = frozenset({
    "APPDATA", "HOME", "LANG", "LC_ALL", "LOCALAPPDATA", "PATH", "PLAYTEST_BROWSER",
    "PLAYWRIGHT_BROWSERS_PATH", "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMDRIVE",
    "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "WINDIR", "XDG_CACHE_HOME",
    "XDG_RUNTIME_DIR",
})


class UploadError(ValueError):
    pass


def stage_upload(source: Path, root: Path, cancelled=None) -> None:
    if cancelled is not None and cancelled():
        raise WorkerCancelled
    suffix = source.suffix.lower()
    if suffix not in {".html", ".zip"}:
        raise UploadError("请上传 HTML 或 ZIP 文件。")
    if suffix == ".html":
        with source.open("rb") as stream:
            contents = stream.read(HTML_LIMIT + 1)
        if len(contents) > HTML_LIMIT:
            raise UploadError("HTML 文件超过 5MB，已拒绝。")
        (root / "index.html").write_bytes(contents)
        return

    if source.stat().st_size > ZIP_LIMIT:
        raise UploadError("ZIP 文件超过 20MB，已拒绝。")
    try:
        result = _run_worker(["unpack", str(source.resolve()), str(root.resolve())], 10,
                             cancelled=cancelled)
    except subprocess.TimeoutExpired as exc:
        raise UploadError("ZIP 解包超时，请减少文件数量和大小后重试。") from exc
    if result.returncode == 3:
        raise UploadError(result.stdout.decode("utf-8"))
    if result.returncode:
        raise UploadError("无法解包 ZIP，请检查压缩包并重新上传。")


def _unpack_zip(source: Path, root: Path) -> None:
    if sys.platform == "linux":
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        limit = min(n for n in (soft, hard, 384 * 1024 * 1024) if n != resource.RLIM_INFINITY)
        resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
    try:
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
            if len(members) > 1024:
                raise UploadError("ZIP 条目超过 1024 项，请只打包游戏所需的文件。")
            if sum(item.file_size for item in members) > ZIP_LIMIT:
                raise UploadError("ZIP 解压后超过 20MB，已拒绝。")
            for item in members:
                if item.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                    raise UploadError("ZIP 仅支持不压缩或 Deflate，请重新打包。")
                name = item.orig_filename
                parts = name.rstrip("/").split("/")
                if (any(ch in name for ch in '\\:<>|?*"') or any(ord(ch) < 32 for ch in name) or
                        any(part in {"", ".", ".."} or part.endswith((" ", ".")) or
                            PureWindowsPath(part).is_reserved() for part in parts)):
                    raise UploadError("ZIP 含越界或无效路径，已拒绝。")
                kind = stat.S_IFMT(item.external_attr >> 16)
                if kind not in {0, stat.S_IFDIR, stat.S_IFREG}:
                    raise UploadError("ZIP 含链接或特殊文件，已拒绝。")
                dest = root.joinpath(*parts)
                if item.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(item) as src, dest.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
    except MemoryError as exc:
        raise UploadError("ZIP 解包超出内存预算，请缩小压缩包后重试。") from exc
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError, zlib.error) as exc:
        raise UploadError("无法读取 ZIP，请重新打包并确认文件未加密。") from exc


def entry_point(root: Path) -> Path:
    index = root / "index.html"
    if index.is_file():
        return index
    nested = [p for p in root.rglob("index.html") if p.is_file()]
    if len(nested) == 1:
        return nested[0]
    if nested:
        raise UploadError("ZIP 包内有多个 index.html，请把游戏入口放在压缩包根目录。")
    raise UploadError("上传内容里找不到 index.html。")


def _public_target(url: str) -> tuple[str, str, int, str]:
    if not url.startswith(("http://", "https://")):
        raise UploadError("URL 须以 http:// 或 https:// 开头。")
    if len(url) > 2048 or "\\" in url or any(ord(c) < 33 or ord(c) == 127 for c in url):
        raise UploadError("URL 格式不合法。")
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").encode("idna").decode("ascii")
        port = parsed.port
    except ValueError as exc:
        raise UploadError("URL 格式不合法。") from exc
    if parsed.username is not None or parsed.password is not None:
        raise UploadError("URL 不得包含登录凭据。")
    if not host or "%" in host:
        raise UploadError("URL 格式不合法。")
    default_port = 443 if parsed.scheme == "https" else 80
    if port is not None and port != default_port:
        raise UploadError("URL 仅支持 HTTP 和 HTTPS 的默认端口。")
    target = quote(parsed.path or "/", safe="/%!$&'()*+,;=:@-._~")
    if parsed.query:
        target += "?" + quote(parsed.query, safe="/%?!$&'()*+,;=:@-._~[]")
    return parsed.scheme, host, default_port, target


def _direct_response(url: str) -> bytes:
    scheme, host, port, target = _public_target(url)
    connection = None
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
        if not addresses:
            raise UploadError("无法解析游戏 URL；也可直接上传 HTML 或 ZIP。")
        for _, _, _, _, addr in addresses:
            ip = ipaddress.ip_address(addr[0])
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            if (not ip.is_global or ip.is_multicast or ip.is_reserved or
                    getattr(ip, "is_site_local", False)):
                raise UploadError("URL 指向内网/回环/保留地址，已拒绝（仅支持公网游戏）。")

        tls = ssl.create_default_context() if scheme == "https" else None
        for family, socktype, proto, _, addr in addresses:
            sock = socket.socket(family, socktype, proto)
            try:
                sock.settimeout(5)
                sock.connect(addr)
                if tls is not None:
                    sock = tls.wrap_socket(sock, server_hostname=host)
                break
            except OSError:
                sock.close()
        else:
            raise UploadError("抓取 URL 失败，建议直接上传 HTML 或 ZIP。")

        connection = http.client.HTTPConnection(host, port, timeout=5)
        connection.sock = sock
        connection.request("GET", target, headers={"User-Agent": "PlayTest-Analyzer", "Connection": "close"})
        with connection.getresponse() as response:
            if 300 <= response.status < 400:
                raise UploadError("游戏 URL 有跳转，请使用直接返回 HTML 的地址或上传文件。")
            if response.status != 200 or response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise UploadError("抓取 URL 失败，请使用直接返回 HTML 的公开地址或上传文件。")
            data = response.read(URL_LIMIT + 1)
        if len(data) > URL_LIMIT:
            raise UploadError("页面超过 2MB，已拒绝。")
        return data
    except (OSError, http.client.HTTPException) as exc:
        raise UploadError("抓取 URL 失败，建议直接上传 HTML 或 ZIP。") from exc
    finally:
        if connection is not None:
            connection.close()


def _linux_worker_tree(worker_pid: int) -> tuple[set[int], set[int]]:
    parents = {}
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for line in (proc / "status").read_text().splitlines():
                if line.startswith("PPid:"):
                    parents[int(proc.name)] = int(line.split()[1])
                    break
        except (OSError, ValueError):
            continue
    descendants = set()
    frontier = [worker_pid]
    while frontier:
        parent = frontier.pop()
        for pid, ppid in parents.items():
            if ppid == parent and pid not in descendants:
                descendants.add(pid)
                frontier.append(pid)
    groups = {worker_pid}
    for pid in descendants | {worker_pid}:
        try:
            group = os.getpgid(pid)
        except ProcessLookupError:
            continue
        if group > 1 and group != os.getpgrp() and (group == worker_pid or group in descendants):
            groups.add(group)
    return groups, descendants


def _signal_linux_worker(worker_pid: int, sig: int, tree: tuple[set[int], set[int]] | None = None) -> None:
    groups, descendants = tree if tree is not None else _linux_worker_tree(worker_pid)
    for pid in groups | descendants:
        try:
            if pid in groups:
                os.killpg(pid, sig)
            else:
                os.kill(pid, sig)
        except ProcessLookupError:
            pass


class _WindowsWorkerJob:
    def __init__(self):
        import ctypes.wintypes

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
            )]

        class BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", ctypes.wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.wintypes.DWORD),
                ("SchedulingClass", ctypes.wintypes.DWORD),
            ]

        class ExtendedLimit(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BasicLimit), ("IoInfo", IoCounters),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        self._kernel.CreateJobObjectW.restype = ctypes.wintypes.HANDLE
        self._kernel.SetInformationJobObject.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_int,
                                                       ctypes.c_void_p, ctypes.wintypes.DWORD]
        self._kernel.SetInformationJobObject.restype = ctypes.wintypes.BOOL
        self._kernel.AssignProcessToJobObject.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.HANDLE]
        self._kernel.AssignProcessToJobObject.restype = ctypes.wintypes.BOOL
        self._kernel.TerminateJobObject.argtypes = [ctypes.wintypes.HANDLE, ctypes.wintypes.UINT]
        self._kernel.TerminateJobObject.restype = ctypes.wintypes.BOOL
        self._kernel.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
        self._kernel.CloseHandle.restype = ctypes.wintypes.BOOL
        self._kernel.CreateToolhelp32Snapshot.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.DWORD]
        self._kernel.CreateToolhelp32Snapshot.restype = ctypes.wintypes.HANDLE
        self._kernel.Thread32First.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p]
        self._kernel.Thread32First.restype = ctypes.wintypes.BOOL
        self._kernel.Thread32Next.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p]
        self._kernel.Thread32Next.restype = ctypes.wintypes.BOOL
        self._kernel.OpenThread.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
        self._kernel.OpenThread.restype = ctypes.wintypes.HANDLE
        self._kernel.ResumeThread.argtypes = [ctypes.wintypes.HANDLE]
        self._kernel.ResumeThread.restype = ctypes.wintypes.DWORD
        self.handle = self._kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError(ctypes.get_last_error(), "无法创建上传 worker Job Object")
        info = ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self._kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            error = ctypes.get_last_error()
            self.close()
            raise OSError(error, "无法配置上传 worker Job Object")

    def assign(self, process) -> None:
        if not self._kernel.AssignProcessToJobObject(self.handle, int(process._handle)):
            raise OSError(ctypes.get_last_error(), "无法将上传 worker 加入 Job Object")

    def resume(self, process) -> None:
        import ctypes.wintypes

        class ThreadEntry(ctypes.Structure):
            _fields_ = [("dwSize", ctypes.wintypes.DWORD), ("cntUsage", ctypes.wintypes.DWORD),
                        ("th32ThreadID", ctypes.wintypes.DWORD),
                        ("th32OwnerProcessID", ctypes.wintypes.DWORD),
                        ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long),
                        ("dwFlags", ctypes.wintypes.DWORD)]

        snapshot = self._kernel.CreateToolhelp32Snapshot(4, 0)  # TH32CS_SNAPTHREAD
        if snapshot == ctypes.c_void_p(-1).value:
            raise OSError(ctypes.get_last_error(), "无法枚举上传 worker 线程")
        entry = ThreadEntry()
        entry.dwSize = ctypes.sizeof(entry)
        resumed = False
        try:
            ok = self._kernel.Thread32First(snapshot, ctypes.byref(entry))
            while ok:
                if entry.th32OwnerProcessID == process.pid:
                    thread = self._kernel.OpenThread(2, False, entry.th32ThreadID)  # THREAD_SUSPEND_RESUME
                    if thread:
                        try:
                            if self._kernel.ResumeThread(thread) != 0xFFFFFFFF:
                                resumed = True
                        finally:
                            self._kernel.CloseHandle(thread)
                ok = self._kernel.Thread32Next(snapshot, ctypes.byref(entry))
        finally:
            self._kernel.CloseHandle(snapshot)
        if not resumed:
            raise OSError("无法恢复上传 worker 线程")

    def terminate(self) -> None:
        if not self._kernel.TerminateJobObject(self.handle, 1):
            raise OSError(ctypes.get_last_error(), "无法终止上传 worker Job Object")

    def close(self) -> None:
        if self.handle:
            self._kernel.CloseHandle(self.handle)
            self.handle = None


class WorkerCancelled(Exception):
    pass


def _terminate_linux_worker(pid: int) -> None:
    import signal

    tree = (set(), set())
    for _ in range(3):
        fresh = _linux_worker_tree(pid)
        merged = (tree[0] | fresh[0], tree[1] | fresh[1])
        _signal_linux_worker(pid, signal.SIGSTOP, merged)
        if fresh[0] <= tree[0] and fresh[1] <= tree[1]:
            tree = merged
            break
        tree = merged
    _signal_linux_worker(pid, signal.SIGTERM, tree)
    _signal_linux_worker(pid, signal.SIGKILL, tree)


def _run_worker(args: list[str], timeout: int, data: bytes = b"", cancelled=None) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if key.upper() in _WORKER_ENV}
    env["PYTHONUTF8"] = "1"
    command = [sys.executable, "-B", "-m", "playtest.upload", *args]

    def wait_for_worker(proc, job=None) -> None:
        deadline = time.monotonic() + timeout
        payload = data
        while True:
            if cancelled is not None and cancelled():
                if sys.platform == "linux":
                    _terminate_linux_worker(proc.pid)
                elif job is not None:
                    job.terminate()
                else:
                    proc.kill()
                proc.communicate()
                raise WorkerCancelled
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if sys.platform == "linux":
                    _terminate_linux_worker(proc.pid)
                elif job is not None:
                    job.terminate()
                else:
                    proc.kill()
                proc.communicate()
                raise subprocess.TimeoutExpired(command, timeout)
            try:
                proc.communicate(input=payload, timeout=min(0.2, remaining))
                return
            except subprocess.TimeoutExpired:
                payload = None

    # Playwright's driver closes its browsers on stdin EOF; its descendants must not keep a capture pipe open.
    with tempfile.TemporaryFile() as stdout:
        if sys.platform == "linux":
            proc = subprocess.Popen(command, cwd=Path(__file__).resolve().parent.parent,
                                    stdin=subprocess.PIPE, stdout=stdout, stderr=subprocess.DEVNULL,
                                    env=env, start_new_session=True)
            try:
                wait_for_worker(proc)
            finally:
                if proc.poll() is None:
                    _terminate_linux_worker(proc.pid)
                    proc.communicate()
        elif sys.platform == "win32":
            job = _WindowsWorkerJob()
            proc = None
            try:
                proc = subprocess.Popen(command, cwd=Path(__file__).resolve().parent.parent,
                                        stdin=subprocess.PIPE, stdout=stdout, stderr=subprocess.DEVNULL,
                                        env=env, creationflags=_CREATE_SUSPENDED)
                try:
                    job.assign(proc)
                except OSError:
                    proc.kill()
                    proc.wait()
                    raise
                try:
                    job.resume(proc)
                except OSError:
                    job.terminate()
                    proc.wait()
                    raise
                try:
                    wait_for_worker(proc, job)
                finally:
                    if proc is not None and proc.poll() is None:
                        job.terminate()
                        proc.wait()
            finally:
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    proc.wait()
                job.close()
        else:
            raise OSError(f"上传 worker 不支持平台 {sys.platform}")
        stdout.seek(0)
        proc.stdout = stdout.read(URL_LIMIT + 1)
    return proc


def _set_subreaper() -> None:
    if sys.platform != "linux":
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def _reap_children() -> None:
    if sys.platform != "linux":
        return
    deadline = time.monotonic() + 2
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            if time.monotonic() >= deadline:
                return
            time.sleep(0.02)


def _deny_network() -> None:
    if sys.platform != "linux":
        return

    class ArgComparison(ctypes.Structure):
        _fields_ = [("arg", ctypes.c_uint), ("op", ctypes.c_int),
                    ("datum_a", ctypes.c_uint64), ("datum_b", ctypes.c_uint64)]

    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add_array.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int,
                                           ctypes.c_uint, ctypes.POINTER(ArgComparison)]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.restype = None
    allow, deny = 0x7FFF0000, 0x00050000  # SCMP_ACT_ALLOW / SCMP_ACT_ERRNO
    ctx = lib.seccomp_init(allow)
    if not ctx:
        raise OSError("Could not initialize the upload network filter")
    try:
        def add(name: bytes, code: int, cmp: ArgComparison | None = None) -> None:
            syscall = lib.seccomp_syscall_resolve_name(name)
            if syscall == -1 or lib.seccomp_rule_add_array(
                ctx, deny | code, syscall, int(cmp is not None), ctypes.byref(cmp) if cmp is not None else None
            ) < 0:
                raise OSError("Could not configure the upload network filter")

        for name in (b"socket", b"socketpair"):
            add(name, errno.EAFNOSUPPORT, ArgComparison(0, 1, socket.AF_UNIX, 0))  # SCMP_CMP_NE
        for name in (b"io_uring_setup", b"io_uring_enter", b"io_uring_register"):
            add(name, errno.ENOSYS)
        if lib.seccomp_load(ctx) < 0:
            raise OSError("Could not activate the upload network filter")
    finally:
        lib.seccomp_release(ctx)


def fetch_public_html(url: str, cancelled=None) -> bytes:
    if cancelled is not None and cancelled():
        raise WorkerCancelled
    _public_target(url)
    try:
        result = _run_worker(["fetch"], 20, url.encode("utf-8"), cancelled=cancelled)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise UploadError("抓取 URL 超时或不可用，建议直接上传 HTML 或 ZIP。") from exc
    if result.returncode == 3:
        raise UploadError(result.stdout.decode("utf-8"))
    if result.returncode != 0:
        raise UploadError("抓取 URL 失败，建议直接上传 HTML 或 ZIP。")
    return result.stdout


class UploadSite:
    def __init__(self, root: Path):
        self.files = {"/" + p.relative_to(root).as_posix(): p
                      for p in root.rglob("*") if p.is_file()}
        self.misses: set[str] = set()
        self.resources_blocked = False
        self.csp = (
            "default-src 'self' data: blob:; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; "
            "style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-src 'self'; "
            "object-src 'none'; base-uri 'none'; form-action 'none'; worker-src 'none'"
        )

    def attach(self, context) -> None:
        context.route("**/*", self._route)
        context.route_web_socket("**/*", self._close_websocket)
        context.on("requestfailed", self._request_failed)

    def _close_websocket(self, ws) -> None:
        self.resources_blocked = True
        ws.close()

    def _request_failed(self, request) -> None:
        if request.url != ORIGIN + "/favicon.ico":
            self.resources_blocked = True

    def _route(self, route) -> None:
        req = route.request
        parsed = urlsplit(req.url)
        if req.method == "GET" and (parsed.scheme, parsed.netloc) == ("https", "playtest-upload.invalid"):
            file = self.files.get(unquote(parsed.path))
            if file is not None:
                media = "application/javascript" if file.suffix.lower() in {".js", ".mjs"} else mimetypes.guess_type(file.name)[0]
                route.fulfill(path=file, content_type=media or "application/octet-stream", headers={
                    "Content-Security-Policy": self.csp,
                    "X-Content-Type-Options": "nosniff",
                })
                return
        if req.url != ORIGIN + "/favicon.ico":
            self.resources_blocked = True
        if len(self.misses) < 1024 and len(req.url) <= 4096:
            self.misses.add(req.url)
        route.abort()

    def is_miss(self, url: str) -> bool:
        return url in self.misses or (self.resources_blocked and urlsplit(url).netloc != "playtest-upload.invalid")


def browser_failure_kind(error) -> str:
    """把浏览器启动失败归成稳定原因码，不向界面泄露原始堆栈。"""
    text = str(error or "")
    if "No usable sandbox" in text or "sandboxing failed" in text.lower():
        return "browser_sandbox_unavailable"
    return "browser_runtime_error" if text else ""


def _isolated_trial(root: Path, entry: Path) -> dict:
    from .agent import POLICIES, run_episode
    from .env import shutdown_browser

    path = entry.resolve().relative_to(root.resolve())
    url = ORIGIN + "/" + quote(path.as_posix())
    site = UploadSite(root)
    try:
        result = run_episode(url, 20261105, POLICIES["curiosity"](seed=20261105),
                             max_steps=20, offline=site, sandboxed=True)
        report = {name: getattr(result, name) for name in (
            "steps", "distinct_states", "reached_over", "reached_win", "render_note",
        )}
        report["action_trace"] = list(result.action_trace)
        report["error"] = bool(result.error)
        report["error_kind"] = browser_failure_kind(result.error)
        report["resources_blocked"] = site.resources_blocked
        report["defect"] = None
        if result.defect and not site.resources_blocked:
            detail = result.defect.get("detail", {})
            report["defect"] = {"kind": result.defect["kind"],
                                "signature": result.defect.get("signature"),
                                "witness": detail.get("witness_prefix"),
                                "detail": {"note": str(detail.get("note", ""))[:400]}}
        return report
    finally:
        shutdown_browser()
        _reap_children()


def run_upload_trial(root: Path, entry: Path, progress=None, cancelled=None) -> SimpleNamespace:
    if progress is not None:
        progress({"type": "stage", "detail": "已暂存上传内容"})
    if cancelled is not None and cancelled():
        if progress is not None:
            progress({"type": "trial_done", "error": True, "error_kind": "cancelled"})
        return SimpleNamespace(error=True, error_kind="cancelled")
    try:
        if progress is not None:
            progress({"type": "trial_started"})
        result = _run_worker(["trial", str(root), str(entry)], 60, cancelled=cancelled)
    except WorkerCancelled:
        if progress is not None:
            progress({"type": "trial_done", "error": True, "error_kind": "cancelled"})
        return SimpleNamespace(error=True, error_kind="cancelled")
    except (subprocess.TimeoutExpired, OSError):
        if progress is not None:
            progress({"type": "trial_done", "error": True})
        return SimpleNamespace(error=True)
    if result.returncode != 0:
        if progress is not None:
            progress({"type": "trial_done", "error": True})
        return SimpleNamespace(error=True)
    try:
        result_ns = SimpleNamespace(**json.loads(result.stdout))
    except (ValueError, TypeError):
        if progress is not None:
            progress({"type": "trial_done", "error": True})
        return SimpleNamespace(error=True)
    if progress is not None:
        progress({"type": "trial_done", "error": bool(result_ns.error),
                  "error_kind": getattr(result_ns, "error_kind", ""),
                  "steps": getattr(result_ns, "steps", 0),
                  "distinct_states": getattr(result_ns, "distinct_states", 0),
                  "reached_win": getattr(result_ns, "reached_win", False)})
    return result_ns


if __name__ == "__main__":
    try:
        if sys.argv[1] == "fetch":
            sys.stdout.buffer.write(_direct_response(sys.stdin.buffer.read().decode("utf-8")))
        elif sys.argv[1] == "unpack":
            _unpack_zip(Path(sys.argv[2]), Path(sys.argv[3]))
        elif sys.argv[1] == "trial":
            _set_subreaper()
            _deny_network()
            sys.stdout.buffer.write(json.dumps(_isolated_trial(Path(sys.argv[2]), Path(sys.argv[3]))).encode("utf-8"))
        else:
            raise SystemExit(2)
    except UploadError as exc:
        sys.stdout.buffer.write(str(exc).encode("utf-8"))
        raise SystemExit(3) from None
