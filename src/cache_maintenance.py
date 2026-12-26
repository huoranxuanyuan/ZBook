# SPDX-License-Identifier: AGPL-3.0-only
"""Conservative cache retention with process leases and recoverable Windows cleanup."""

from contextlib import ExitStack, contextmanager
from pathlib import Path
import ctypes
import hashlib
import json
import logging
import os
import re
import stat
import threading
import time
import uuid

DAY = 86400
COVER_DAYS = 7
COVER_LIMIT = 100_000_000
LOG_DAYS = 30
LEGACY_GRACE = DAY
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()
_GUARD_STATE = threading.local()
LOG = logging.getLogger(__name__)


def native_recycle(paths):
    """IFileOperation requires recycling; there is deliberately no delete fallback."""
    if os.name != "nt":
        raise OSError("此平台未启用回收站清理，文件已保留")
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32")
    kernel.GetDriveTypeW.argtypes = [w.LPCWSTR]
    kernel.GetDriveTypeW.restype = w.UINT
    if any(kernel.GetDriveTypeW(str(Path(p).anchor)) != 3 for p in paths):
        raise OSError("此位置不保证支持回收站，缓存已保留")

    class GUID(ctypes.Structure):
        _fields_ = [("bytes", ctypes.c_ubyte * 16)]

        def __init__(self, value):
            super().__init__((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le))

    ole = ctypes.OleDLL("ole32")
    shell = ctypes.WinDLL("shell32")
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, w.DWORD]
    ole.CoInitializeEx.restype = ctypes.c_long
    ole.CoCreateInstance.argtypes = [
        ctypes.POINTER(GUID),
        ctypes.c_void_p,
        w.DWORD,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole.CoCreateInstance.restype = ctypes.c_long
    shell.SHCreateItemFromParsingName.argtypes = [
        w.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    shell.SHCreateItemFromParsingName.restype = ctypes.c_long

    def checked(hr):
        if hr < 0:
            raise OSError(f"回收站操作失败：0x{hr & 0xffffffff:08X}")

    def call(obj, index, args=(), values=(), restype=ctypes.c_long):
        method = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents[index]
        return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *args)(method)(obj, *values)

    initialized = ole.CoInitializeEx(None, 2)
    checked(initialized)
    operation = ctypes.c_void_p()
    items = []
    try:
        checked(
            ole.CoCreateInstance(
                ctypes.byref(GUID("3ad05575-8857-4850-9277-11b85bdb8e09")),
                None,
                1,
                ctypes.byref(GUID("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8")),
                ctypes.byref(operation),
            )
        )
        # FOFX_RECYCLEONDELETE, EARLYFAILURE, SILENT, NOCONFIRMATION,
        # NOERRORUI, NO_CONNECTED_ELEMENTS, ALLOWUNDO.
        checked(
            call(
                operation,
                5,
                (w.DWORD,),
                (0x00080000 | 0x00100000 | 0x0004 | 0x0010 | 0x0400 | 0x2000 | 0x0040,),
            )
        )
        for path in paths:
            item = ctypes.c_void_p()
            checked(
                shell.SHCreateItemFromParsingName(
                    str(path),
                    None,
                    ctypes.byref(GUID("43826d1e-e718-42ee-bc55-a1e261c37bfe")),
                    ctypes.byref(item),
                )
            )
            items.append(item)
            checked(call(operation, 18, (ctypes.c_void_p, ctypes.c_void_p), (item, None)))
        checked(call(operation, 21))
        aborted = w.BOOL()
        checked(call(operation, 22, (ctypes.POINTER(w.BOOL),), (ctypes.byref(aborted),)))
        if aborted:
            raise OSError("部分文件未能移入回收站，已保留以待下次重试")
    finally:
        for item in items:
            call(item, 2, restype=w.ULONG)
        if operation:
            call(operation, 2, restype=w.ULONG)
        ole.CoUninitialize()


def _lock(stream, wait=False):
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))


def _unlock(stream):
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream, fcntl.LOCK_UN)


def touch_covers(rows, folder):
    folder = Path(folder).resolve()
    for row in rows:
        path = Path(row.path)
        try:
            if path.resolve().parent == folder and re.fullmatch(
                r"[0-9a-f]{64}\.(jpg|png|webp)", path.name
            ):
                os.utime(path, None)
        except OSError:
            pass


@contextmanager
def _hold_mutex(mutex, stopping):
    # Exit must not queue behind another instance doing slow share I/O.
    deadline = time.monotonic() + 20
    while not mutex.acquire(timeout=0.02):
        if stopping.is_set() or time.monotonic() >= deadline:
            raise TimeoutError("另一清理任务正在运行，本次保留缓存")
    try:
        yield
    finally:
        mutex.release()


def _evidence(path):
    # Parent folders have passed safe(). Missing records and unreadable records
    # are distinct: only genuine absence can use the legacy fallback.
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("转换记录路径异常")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("转换记录格式异常")
    return data


def _file_identity(info):
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise OSError("文件类型无法确认")
    stamp = tuple(getattr(info, name, 0) for name in ("st_dev", "st_ino", "st_size", "st_mtime_ns"))
    if not all(isinstance(part, int) and part > 0 for part in stamp):
        raise OSError("文件身份或时间戳无法确认")
    return stamp


@contextmanager
def _history_read_guard(path, *, may_move):
    """只在复核至回收交接期间限制写入。候选副本保留移动权限。"""
    if os.name != "nt":
        raise OSError("此平台无法确认历史文件的共享方式，保留副本")
    try:
        import _winapi
    except ImportError as exc:
        raise OSError("缺少 Windows 文件共享接口，保留副本") from exc
    # FILE_SHARE_READ | (FILE_SHARE_DELETE if may_move else 0)
    mode = 0x00000001 | (0x00000004 if may_move else 0)
    handle = _winapi.CreateFile(
        str(path), _winapi.GENERIC_READ, mode, 0, _winapi.OPEN_EXISTING, 0, 0
    )
    try:
        yield
    finally:
        _winapi.CloseHandle(handle)


@contextmanager
def _stage_history(paths, proofs, stopping):
    """Isolate verified Windows copies from later reuse of their original names."""
    staged = {}
    try:
        for original in paths:
            if stopping.is_set():
                raise InterruptedError("已停止回收历史副本")
            # Windows rename never overwrites. A changed source must not reach the shell.
            pending = original.with_name(f".ZBook回收中-{uuid.uuid4().hex}-{original.name}")
            original.rename(pending)
            staged[original] = pending
            if _file_identity(pending.lstat()) != proofs[original][0]:
                raise OSError("缓存副本在交接时被替换，停止回收")
        yield list(staged.values())
    finally:
        for original, pending in staged.items():
            try:
                pending.rename(original)
            except FileNotFoundError:
                pass  # Already in the Recycle Bin.
            except OSError:
                LOG.warning("未能还原缓存副本，保留在 %s", pending, exc_info=True)


def _history_digest(path, proofs, stopping):
    if stopping.is_set():
        raise InterruptedError("停止核验历史导出文件")
    stamp = _file_identity(path.stat())
    if path in proofs:
        previous, digest = proofs[path]
        if previous != stamp:
            raise OSError("本轮核验期间文件已更改")
        return digest
    if stopping.is_set():
        raise InterruptedError("停止核验历史导出文件")
    value = hashlib.sha256()
    with path.open("rb") as stream:
        if _file_identity(os.fstat(stream.fileno())) != stamp:
            raise OSError("打开文件时身份已更改")
        while not stopping.is_set():
            block = stream.read(1024 * 1024)
            if not block:
                break
            value.update(block)
        else:
            raise InterruptedError("停止核验历史导出文件")
        if stream.tell() != stamp[2] or _file_identity(os.fstat(stream.fileno())) != stamp:
            raise OSError("文件未完整读取或读取期间已更改")
    if _file_identity(path.stat()) != stamp:
        raise OSError("核验后文件已更改")
    digest = value.digest()
    proofs[path] = stamp, digest
    return digest


def _declared_targets(row):
    # A prior completion flag, an extension, or equal sizes alone are not proof.
    outputs = [Path(p) for p in row["outputs"]]
    formats = [p.suffix[1:].lower() for p in outputs]
    if not formats or len(set(formats)) != len(formats) or set(formats) - {"epub", "mobi"}:
        raise ValueError("输出格式缺失、重复或不受支持")
    if "requested_formats" in row:
        requested = row["requested_formats"]
        if (
            not isinstance(requested, list)
            or len(requested) != len(formats)
            or not all(isinstance(fmt, str) for fmt in requested)
            or set(requested) != set(formats)
        ):
            raise ValueError("请求格式与实际输出不一致")
    return dict(zip(formats, outputs))


def _output_pairs(row, files):
    targets = _declared_targets(row)
    # Older records may lack requested_formats. Only an exact counterpart, not
    # an encoder input, temporary staging file or a different format, can qualify.
    by_name = {p.name: p for p in files}
    if any("book." + fmt not in by_name for fmt in targets):
        raise ValueError("缺少对应的中间文件")
    return [(by_name["book." + fmt], target) for fmt, target in targets.items()]


class CacheMaintenance:
    def __init__(self, root, cover_dir=None, kind="gui", recycle=None, clock=None):
        self.root = Path(root).resolve()
        self.cover_dir = Path(cover_dir or self.root / "data" / "covers").resolve()
        self.folder = self.root / "archive" / "maintenance"
        self.leases = self.folder / "leases"
        self.leases.mkdir(parents=True, exist_ok=True)
        self.token = uuid.uuid4().hex
        self.resources = []
        self.protected = []
        self.kind = kind
        self.clock = clock or time.time
        self.recycle = recycle or native_recycle
        self.closed = False
        self.worker = None
        self.stopping = threading.Event()
        self.lease_path = self.leases / (self.token + ".lock")
        self.meta_path = self.leases / (self.token + ".json")
        with self.guard():
            self.handle = self.lease_path.open("w+b")
            self.handle.write(b"0")
            self.handle.flush()
            _lock(self.handle)
            self._save_meta()

    @contextmanager
    def guard(self):
        key = str(self.root)
        with _LOCKS_GUARD:
            mutex = _LOCKS.setdefault(key, threading.RLock())
        with _hold_mutex(mutex, self.stopping):
            active = getattr(_GUARD_STATE, "roots", set())
            if key in active:
                yield
                return
            path = self.folder / "guard.lock"
            with path.open("a+b") as stream:
                if stream.tell() == 0:
                    stream.write(b"0")
                    stream.flush()
                deadline = time.monotonic() + 20
                while True:
                    try:
                        _lock(stream)
                        break
                    except OSError:
                        if self.stopping.is_set() or time.monotonic() >= deadline:
                            raise TimeoutError("另一清理任务正在运行，本次保留缓存")
                        time.sleep(0.02)
                _GUARD_STATE.roots = active | {key}
                try:
                    yield
                finally:
                    _GUARD_STATE.roots = active
                    _unlock(stream)

    def _save_meta(self):
        self.meta_path.write_text(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "parent_pid": os.getppid(),
                    "kind": self.kind,
                    "resources": [str(p) for p in self.resources],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def protect_resource(self, path):
        path = Path(path).resolve()
        if not path.is_relative_to(self.root / "archive"):
            raise ValueError("缓存资源不在软件工作目录内")
        with self.guard():
            self.resources.append(path)
            self._save_meta()

    def _live(self):
        live = []
        stale = []
        expired = []
        for path in self.leases.glob("*.lock"):
            metadata = path.with_suffix(".json")
            try:
                data = json.loads(metadata.read_text(encoding="utf-8"))
            except OSError, ValueError:
                data = {}
            if (
                not isinstance(data, dict)
                or not isinstance(data.get("resources"), list)
                or not all(
                    isinstance(p, str) and Path(p).is_relative_to(self.root / "archive")
                    for p in data["resources"]
                )
            ):
                data = {}
            if path == self.lease_path and not self.closed:
                live.append((path.stem, data))
                continue
            try:
                with path.open("r+b") as stream:
                    _lock(stream)
                    _unlock(stream)
            except OSError:
                live.append((path.stem, data))
                continue
            stale.extend([path, metadata])
            expired.extend(Path(p) for p in data.get("resources", []))
        return live, stale, expired

    def safe(self, path):
        path = Path(path).absolute()
        try:
            if (
                not path.exists()
                or path == self.root
                or not path.resolve().is_relative_to(self.root)
            ):
                return False
            for part in [path] + list(path.parents):
                if part == self.root:
                    break
                if part.is_symlink() or getattr(part.lstat(), "st_file_attributes", 0) & 0x400:
                    return False
            return (
                path.is_relative_to(self.root / "archive")
                or path.parent == self.cover_dir
                or path.is_relative_to(self.root / "data" / "browser-search")
            )
        except OSError:
            return False

    def _saved_outputs(self):
        path = self.folder / "protected-outputs.json"
        try:
            values = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return set()
        if not isinstance(values, list) or not all(
            isinstance(p, str) and Path(p).is_absolute() for p in values
        ):
            raise ValueError("成品保护记录异常，暂停回收")
        return set(values)

    def remember_outputs(self, outputs):
        # All callers hold the process guard. An unreadable index must never be
        # overwritten with an empty set. Only publish a fully written replacement.
        saved = self._saved_outputs()
        added = set()
        for output in dict.fromkeys(map(Path, outputs)):
            if self.stopping.is_set():
                raise InterruptedError("退出时暂停历史缓存处理")
            path = output.resolve(strict=True)
            if path.is_relative_to(self.root / "archive") or path.is_relative_to(self.cover_dir):
                added.add(str(path))
        if added - saved:
            target = self.folder / "protected-outputs.json"
            pending = target.with_suffix(".pending")
            pending.write_text(
                json.dumps(sorted(saved | added), ensure_ascii=False), encoding="utf-8"
            )
            pending.replace(target)

    def _record(self, path, size, reason, error=""):
        line = {
            "time": self.clock(),
            "path": str(path),
            "bytes": size,
            "reason": reason,
            "result": "retained" if error else "recycled",
            "error": error,
        }
        try:
            with (
                self.folder
                / ("cleanup-" + time.strftime("%Y%m%d", time.localtime(self.clock())) + ".jsonl")
            ).open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            LOG.exception("无法保存缓存清理记录")

    def _recycle(self, paths, reason, protected=(), *, proofs=None):
        if not paths:
            return 0
        protected = [Path(p).resolve() for p in list(protected) + list(self._saved_outputs())] + [
            Path(p) for p in self.protected
        ]
        candidates = []
        sizes = {}
        for path in dict.fromkeys(Path(p) for p in paths):
            if self.stopping.is_set() and self.worker is threading.current_thread():
                return 0
            if not self.safe(path):
                continue
            resolved = path.resolve()
            if any(
                resolved == p or p.is_relative_to(resolved) or resolved.is_relative_to(p)
                for p in protected
            ):
                continue
            candidates.append(path)
            try:
                sizes[path] = (
                    sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
                    if path.is_dir()
                    else path.stat().st_size
                )
            except OSError:
                sizes[path] = 0
        if not candidates or (self.stopping.is_set() and self.worker is threading.current_thread()):
            return 0
        with ExitStack() as held:
            if proofs is not None:
                removable = set(candidates)
                # 原地覆写后也可能恢复原修改时间。仅重读本轮待处理的文件对。
                for path, (stamp, expected) in proofs.items():
                    if self.stopping.is_set():
                        return 0
                    held.enter_context(_history_read_guard(path, may_move=path in removable))
                    fresh = {}
                    observed = _history_digest(path, fresh, self.stopping)
                    if fresh[path][0] != stamp or observed != expected:
                        raise OSError("回收前内容或文件身份发生变化，保留历史副本")
                for path, (stamp, _) in proofs.items():
                    if self.stopping.is_set():
                        return 0
                    if _file_identity(path.stat()) != stamp:
                        raise OSError("回收前文件发生变化，保留历史副本")
                if self.stopping.is_set():
                    return 0
            error = ""
            try:
                if proofs is not None and self.recycle is native_recycle and os.name == "nt":
                    with _stage_history(candidates, proofs, self.stopping) as staged:
                        if not self.stopping.is_set():
                            self.recycle(staged)
                else:
                    self.recycle(candidates)
            except Exception as exc:
                error = str(exc)
                LOG.info("缓存清理稍后重试：%s", error)
        count = 0
        for path in candidates:
            remaining = path.exists()
            count += not remaining
            self._record(path, sizes[path], reason, (error or "文件仍被占用") if remaining else "")
        return count

    @staticmethod
    def _intermediates(work):
        files = []
        for path in Path(work).iterdir():
            if path.name not in ("book.epub", "book.mobi", "encoder.epub") and not re.fullmatch(
                r"\.ZBook写入中-[0-9a-f]{32}\.tmp", path.name
            ):
                continue
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise OSError("无法确认中间文件的类型")
            files.append(path)
        return files

    def cleanup_work(self, work, outputs=(), reason="转换中间文件"):
        try:
            with self.guard():
                self.remember_outputs(outputs)
                # All eligible paths are local. Any output in a cleanup location
                # is now in the durable protection index read by _recycle.
                return self._recycle(self._intermediates(work), reason)
        except Exception:
            LOG.exception("转换缓存暂未清理，导出结果不受影响")
            return 0

    def _run_jobs(self, run):
        jobs = []
        pending = {}
        for job in run.iterdir():
            if self.stopping.is_set():
                return [], {}
            if not re.fullmatch(r"[0-9a-f]{32}", job.name):
                continue
            if not job.is_dir() or not self.safe(job):
                raise OSError("无法核实任务工作目录")
            jobs.append(job)
            files = self._intermediates(job)
            if files:
                pending[job] = files
        return jobs, pending

    def _read_run(self, run, jobs, pending, protected):
        # A different batch may own a candidate as its input or final output.
        # Keep the reference and its evidence together. Do not probe remote
        # targets while indexing reports belonging to already clean batches.
        def collect(row, evidence):
            if not isinstance(row, dict):
                raise ValueError("无效的转换记录")
            # Recover usable references even when a different field is corrupt.
            outputs = row.get("outputs")
            valid = isinstance(outputs, list)
            values = list(outputs) if valid else [outputs]
            if row.get("input"):
                values.append(row["input"])
            for value in values:
                if not isinstance(value, str) or not Path(value).is_absolute():
                    valid = False
                    continue
                reference = Path(os.path.normpath(value))
                if reference.is_relative_to(self.root / "archive"):
                    protected.update((reference, evidence))
            key = row.get("id")
            if not valid or not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key):
                raise ValueError("任务编号或引用不完整")
            return key

        report = run / "report.json"
        data = _evidence(report)
        summaries = {}
        if data is not None:
            if data.get("run_id", run.name) != run.name or not isinstance(
                data.get("results"), list
            ):
                raise ValueError("批次报告不完整")
            for row in data["results"]:
                if self.stopping.is_set():
                    return {}
                key = collect(row, report)
                if key in summaries:
                    raise ValueError("批次报告包含重复任务")
                summaries[key] = row
        records = {}
        for job in jobs:
            if self.stopping.is_set():
                return {}
            evidence = job / "result.json"
            summary = summaries.get(job.name)
            try:
                row = _evidence(evidence)
                if row is None and summary is None and not any(job.iterdir()):
                    continue
                if collect(row, evidence) != job.name:
                    raise ValueError("任务编号不匹配")
            except OSError, ValueError, TypeError:
                if summary is None:
                    raise  # No independent record to cover cross-batch references.
                # A partial summary cannot stand in for an unreadable result.
                if summary.get("status") == "完成":
                    _declared_targets(summary)
                elif summary.get("status") not in ("已停止", "失败", "部分完成") or not summary.get(
                    "input"
                ):
                    raise ValueError("缺少独立的任务引用")
                protected.add(run)
                LOG.info("任务结果缺失或异常，仅采用批次报告保护引用，暂不清理该批")
                continue
            keys = ("input", "outputs", "status", "requested_formats", "published_verified")
            if data is not None and (
                summary is None or any(row.get(k) != summary.get(k) for k in keys)
            ):
                protected.add(run)
                LOG.info("任务与批次记录不一致，保留该批次")
                continue
            if job in pending:
                records[job] = row
        return records

    def _sweep_history(self, plans, resources):
        protected = set()
        ready = {}
        for run, (jobs, pending) in plans.items():
            if self.stopping.is_set():
                return
            records = self._read_run(run, jobs, pending, protected)
            if pending:
                ready[run] = pending, records
        resources.extend(protected)
        # Files already known to be retained never need a share probe.
        keep = protected | {Path(p) for p in self._saved_outputs()} | set(self.protected)
        proofs = {}
        eligible = []
        outputs = set()
        for run, (pending, records) in ready.items():
            if run in protected:
                continue
            for job, files in pending.items():
                if self.stopping.is_set():
                    return
                row = records.get(job, {})
                if row.get("status") != "完成" or not row.get("outputs"):
                    continue
                try:
                    pairs = [
                        (p, target) for p, target in _output_pairs(row, files) if p not in keep
                    ]
                    for local, target in pairs:
                        digest = _history_digest(local, proofs, self.stopping)
                        if digest != _history_digest(target, proofs, self.stopping):
                            raise OSError("成品已更改")
                except OSError, ValueError:
                    LOG.info("历史导出不完整、不可达或内容不符，保留副本和记录")
                    continue
                eligible.extend(local for local, _ in pairs)
                outputs.update(target for _, target in pairs)
        if eligible and not self.stopping.is_set():
            self.remember_outputs(outputs)
            verified = {p: proofs[p] for p in outputs.union(eligible)}
            self._recycle(eligible, "已结束或异常退出的转换缓存", resources, proofs=verified)
        # Keep all retry evidence for this pass, including partial recycle failures.
        resources.extend(ready)

    def _legacy_active(self, live):
        if os.name != "nt":
            return False
        # Older releases have no leases. Their visible main window must also be respected.
        from ctypes import wintypes as w

        pids = {os.getpid()}
        for _, data in live:
            pids.update([data.get("pid"), data.get("parent_pid")])
        found = []
        user = ctypes.windll.user32
        callback_type = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

        def visit(hwnd, _):
            if not user.IsWindowVisible(hwnd):
                return True
            title = ctypes.create_unicode_buffer(256)
            user.GetWindowTextW(hwnd, title, 256)
            if title.value.startswith("ZBook"):
                pid = w.DWORD()
                user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value not in pids:
                    found.append(pid.value)
            return True

        callback = callback_type(visit)
        user.EnumWindows(callback, 0)
        return bool(found)

    def _sweep_locked(self):
        now = self.clock()
        live, stale, expired = self._live()
        if any("resources" not in data for _, data in live):
            LOG.warning("活动实例的缓存租约不完整，暂停本轮清理")
            return
        resources = [Path(p).resolve() for _, data in live for p in data.get("resources", [])]
        other = any(token != self.token for token, _ in live) or self._legacy_active(live)
        preview = self.root / "archive" / "preview-cache"
        if preview.is_dir():
            for folder in preview.iterdir():
                if self.stopping.is_set():
                    return
                if not folder.is_dir() or not re.fullmatch(r"[0-9a-f]{32}", folder.name):
                    continue
                if any(
                    folder.resolve() == p or folder.resolve().is_relative_to(p) for p in resources
                ):
                    continue
                if other and folder not in expired and now - folder.stat().st_mtime < LEGACY_GRACE:
                    continue
                files = list(folder.iterdir())
                if all(
                    p.is_file()
                    and re.fullmatch(r"[a-zA-Z0-9]+-\d+\.(json\.gz|json\.pending)", p.name)
                    for p in files
                ):
                    self._recycle([folder], "退出或异常退出的预览缓存", resources)
        runs = self.root / "archive" / "runs"
        plans = {}
        # A live writer or an unfinished run can still be creating references.
        # Wait for a complete, stable history before selecting other jobs.
        busy = other or any(runs.is_relative_to(p) or p.is_relative_to(runs) for p in resources)
        if not busy and runs.is_dir():
            for run in runs.iterdir():
                if self.stopping.is_set():
                    return
                if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", run.name):
                    continue
                if not run.is_dir() or not self.safe(run):
                    LOG.info("无法核实历史批次路径，暂停本轮维护")
                    return
                try:
                    plans[run] = self._run_jobs(run)
                except OSError:
                    LOG.info("暂时无法列出任务，无法排除跨批次引用，本轮保留历史缓存")
                    return
        if any(pending for _, pending in plans.values()):
            try:
                self._sweep_history(plans, resources)
            except OSError, ValueError, TypeError:
                LOG.info("数据不完整或输出已变化，本轮保留历史副本及其引用")
                return
        if self.stopping.is_set():
            return
        if not other:
            self._sweep_covers(now, resources)
            if not self.stopping.is_set():
                self._sweep_browser(now, resources)
            if not self.stopping.is_set() and not busy:
                self._sweep_logs(now, resources)
        empty = []
        for name in ("runs", "cover-search", "outline"):
            if self.stopping.is_set():
                return
            base = self.root / "archive" / name
            if not base.is_dir():
                continue
            for folder in base.rglob("*"):
                if self.stopping.is_set():
                    return
                if (
                    folder.is_dir()
                    and re.fullmatch(
                        r"(?:[0-9a-f]{32}|\d{8}-\d{6}-[0-9a-f]{6}|\d{15,20})", folder.name
                    )
                    and self.safe(folder)
                    and not any(folder.iterdir())
                ):
                    empty.append(folder)
        self._recycle(empty, "已清空的任务缓存目录", resources)
        self._recycle([p for p in stale if p.exists()], "已结束任务的缓存锁", resources)

    def _sweep_covers(self, now, resources):
        if not self.cover_dir.is_dir() or not self.cover_dir.is_relative_to(self.root):
            return
        files = [
            p
            for p in self.cover_dir.iterdir()
            if p.is_file()
            and re.fullmatch(r"[0-9a-f]{64}\.(jpg|png|webp|json)", p.name)
            and self.safe(p)
        ]
        protected = set(self.protected) | {p.resolve() for p in self._saved_outputs_as_paths()}
        candidates = [p for p in files if p.resolve() not in protected]
        expired = [p for p in candidates if now - self._cover_last_used(p) > COVER_DAYS * DAY]
        self._recycle(expired, "超过7天未使用的封面缓存", resources)
        self._prune_cover_manifests(resources)
        remaining = [p for p in files if p.exists()]
        size = sum(p.stat().st_size for p in remaining)
        remove = []
        for p in sorted(remaining, key=self._cover_last_used):
            if size <= COVER_LIMIT:
                break
            if p.resolve() in protected:
                continue
            remove.append(p)
            size -= p.stat().st_size
        self._recycle(remove, "封面缓存超过100MB，淘汰最久未用文件", resources)
        self._prune_cover_manifests(resources)

    def _sweep_browser(self, now, resources):
        # Old data/browser-search is included for upgrades. Live leases and the
        # shared render lock protect all profiles, even if lease setup failed.
        for root in (
            self.root / "archive" / "browser-search",
            self.root / "data" / "browser-search",
        ):
            if not root.is_dir() or not self.safe(root):
                continue
            if any(root.resolve() == p or p.is_relative_to(root.resolve()) for p in resources):
                continue
            try:
                with (root / ".render.lock").open("a+b") as guard:
                    if guard.tell() == 0:
                        guard.write(b"0")
                        guard.flush()
                    try:
                        _lock(guard)
                    except OSError:
                        continue
                    try:
                        files = [
                            p
                            for p in root.iterdir()
                            if p.is_file()
                            and re.fullmatch(r"[0-9a-f]{64}\.(html|log)", p.name)
                            and self.safe(p)
                        ]
                        remaining = sum(p.stat().st_size for p in files)
                        remove = []
                        for path in sorted(files, key=lambda p: p.stat().st_mtime):
                            if now - path.stat().st_mtime > 7 * DAY or remaining > 32_000_000:
                                remove.append(path)
                                remaining -= path.stat().st_size
                        self._recycle(remove, "浏览器检索缓存保留7天、最多32MB", resources)
                        profile = root / "profile"
                        if profile.is_dir() and self.safe(profile):
                            # Never follow junctions when measuring browser data.
                            size = sum(
                                p.stat().st_size
                                for p in profile.rglob("*")
                                if p.is_file() and self.safe(p)
                            )
                            if now - profile.stat().st_mtime > 7 * DAY or size > 128_000_000:
                                self._recycle(
                                    [profile], "闲置7天或超过128MB的独立搜索浏览器配置", resources
                                )
                    finally:
                        _unlock(guard)
            except OSError:
                LOG.info("浏览器缓存正在使用，本次保留")

    def _cover_last_used(self, path):
        used = path.stat().st_mtime
        if path.suffix == ".json":
            try:
                for row in json.loads(path.read_text(encoding="utf-8")):
                    image = Path(row["path"])
                    if image.resolve().parent == self.cover_dir and self.safe(image):
                        used = max(used, image.stat().st_mtime)
            except OSError, ValueError, KeyError, TypeError:
                pass
        return used

    def _prune_cover_manifests(self, resources):
        # Stale manifests are never used after one of their referenced images was evicted.
        invalid = []
        for path in self.cover_dir.glob("*.json"):
            if not re.fullmatch(r"[0-9a-f]{64}\.json", path.name):
                continue
            try:
                rows = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(rows, list) and any(not Path(row["path"]).is_file() for row in rows):
                    invalid.append(path)
            except OSError, ValueError, KeyError, TypeError:
                continue
        self._recycle(invalid, "封面图片已清理，对应检索索引失效", resources)

    def _saved_outputs_as_paths(self):
        return [Path(p) for p in self._saved_outputs()]

    def _sweep_logs(self, now, resources):
        cutoff = now - LOG_DAYS * DAY
        candidates = []
        roots = [
            self.root / "archive" / name
            for name in ("runs", "cover-search", "outline", "logs", "maintenance")
        ]
        allowed = {
            "progress.log",
            "encoder.log",
            "error.log",
            "result.json",
            "report.json",
            "application.log",
        }
        for root in roots:
            if not root.is_dir():
                continue
            for p in root.rglob("*"):
                if self.stopping.is_set():
                    return
                name = p.name
                if name not in allowed and not re.fullmatch(
                    r"(?:application-\d{8}\.log|conversion-error-\d+\.log|cleanup-\d{8}\.jsonl)",
                    name,
                ):
                    continue
                if p.is_file() and p.stat().st_mtime < cutoff and self.safe(p):
                    candidates.append(p)
        self._recycle(candidates, "保留30天后的任务与错误日志", resources)

    def sweep(self, protected=None):
        started = time.monotonic()
        try:
            if protected is not None:
                local = []
                for path in protected:
                    if self.stopping.is_set():
                        return
                    resolved = path.resolve()
                    if resolved.is_relative_to(self.root):
                        local.append(resolved)
                self.protected = local
            with self.guard():
                if not self.stopping.is_set():
                    self._sweep_locked()
        except Exception:
            LOG.exception("自动清理暂未完成，缓存已保留")
        finally:
            LOG.debug("空闲缓存维护 %.3f 秒", time.monotonic() - started)

    def start_sweep(self, protected=()):
        if self.stopping.is_set() or self.worker is not None and self.worker.is_alive():
            return
        # Scheduling runs on the UI thread. Resolve selected covers in the worker.
        snapshot = tuple(dict.fromkeys(Path(p) for p in protected if p))
        self.worker = threading.Thread(
            target=self.sweep, args=(snapshot,), name="zbook-cache-maintenance", daemon=True
        )
        self.worker.start()

    def finish(self):
        if self.closed:
            return
        started = time.monotonic()
        self.stopping.set()
        try:
            if self.worker is not None:
                self.worker.join()
            with self.guard():
                for resource in self.resources:
                    if (
                        resource.parent == self.root / "archive" / "preview-cache"
                        and resource.exists()
                    ):
                        self._recycle(
                            [
                                p
                                for p in resource.iterdir()
                                if p.is_file()
                                and re.fullmatch(
                                    r"[a-zA-Z0-9]+-\d+\.(json\.gz|json\.pending)", p.name
                                )
                            ],
                            "正常退出的章节预览缓存",
                        )
                        if not list(resource.iterdir()):
                            self._recycle([resource], "空预览缓存目录")
                _unlock(self.handle)
                self.handle.close()
                self.closed = True
                # Normal shutdown owns only this lease and its preview files.
                # Startup and scheduled idle maintenance handle earlier sessions.
                self._recycle([self.lease_path, self.meta_path], "已结束任务的缓存锁")
                if any(p.name == "browser-search" for p in self.resources):
                    live, _, _ = self._live()
                    if not live and not self._legacy_active(live):
                        self._sweep_browser(self.clock(), [])
        except Exception:
            LOG.exception("退出清理未完成，将在下次启动补清")
            if not self.handle.closed:
                self.handle.close()
            self.closed = True
        finally:
            LOG.debug("本次缓存收尾 %.3f 秒", time.monotonic() - started)

    def __del__(self):
        handle = getattr(self, "handle", None)
        if handle is not None and not handle.closed:
            handle.close()


def verify_published_files(work, outputs):
    for output in outputs:
        target = Path(output)
        source = Path(work) / ("book" + target.suffix.lower())
        if not target.is_file() or source.stat().st_size != target.stat().st_size:
            raise OSError("导出文件校验失败，中间文件已保留")
        with source.open("rb") as a, target.open("rb") as b:
            if (
                hashlib.file_digest(a, "sha256").digest()
                != hashlib.file_digest(b, "sha256").digest()
            ):
                raise OSError("导出文件内容校验失败，中间文件已保留")


class _NoMaintenance:
    """Unavailable cleanup must never prevent importing, searching, or exporting."""

    def protect_resource(self, *args, **kwargs):
        pass

    def cleanup_work(self, *args, **kwargs):
        return 0

    def start_sweep(self, *args, **kwargs):
        pass

    def finish(self):
        pass


def create_maintenance(root, cover_dir=None, kind="gui"):
    try:
        return CacheMaintenance(root, cover_dir, kind)
    except Exception:
        LOG.exception("本次未能初始化自动清理，保留缓存并继续正常使用")
        return _NoMaintenance()
