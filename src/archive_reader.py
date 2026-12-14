# SPDX-License-Identifier: AGPL-3.0-only
"""Sequential Windows libarchive input for comic archives without archive-controlled disk paths."""

from contextlib import contextmanager
import ctypes as C
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import tempfile

MAX_ENTRIES = 20000
UNAVAILABLE = "当前系统缺少所需的压缩包读取组件，请更新 Windows，或先解压后导入图片文件夹。"


@lru_cache(maxsize=1)
def library():
    p, name = C.c_void_p, C.c_wchar_p
    try:
        # Search the Windows system directory only, never the book directory.
        lib = C.CDLL("archiveint.dll", winmode=0x800)
        for symbol, result, args in [
            ("archive_read_new", p, []),
            ("archive_read_free", C.c_int, [p]),
            ("archive_read_open_filename_w", C.c_int, [p, name, C.c_size_t]),
            ("archive_read_next_header", C.c_int, [p, C.POINTER(p)]),
            ("archive_read_data", C.c_ssize_t, [p, p, C.c_size_t]),
            ("archive_entry_filetype", C.c_int, [p]),
            ("archive_entry_size", C.c_int64, [p]),
            ("archive_entry_pathname_w", name, [p]),
            ("archive_entry_hardlink_w", name, [p]),
            ("archive_entry_is_encrypted", C.c_int, [p]),
            ("archive_error_string", C.c_char_p, [p]),
        ]:
            fn = getattr(lib, symbol)
            fn.restype, fn.argtypes = result, args
        return lib
    except (AttributeError, OSError, TypeError) as exc:
        raise ValueError(UNAVAILABLE) from exc


def check(lib, handle, code):
    if code < 0:
        error = (lib.archive_error_string(handle) or b"").decode("utf-8", "replace")
        raise ValueError(
            "无法读取压缩包。请检查加密、分卷、损坏或不受支持的压缩方式。" + error[:160]
        )


@contextmanager
def reader(path):
    lib = library()
    handle = lib.archive_read_new()
    if not handle:
        raise MemoryError("无法创建压缩包读取器")
    try:
        ext = Path(path).suffix.lower()
        if ext in (".7z", ".cb7"):
            modules = ["format_7zip"]
        elif ext in (".rar", ".cbr"):
            modules = ["format_rar", "format_rar5"]
        else:
            modules = ["format_tar"]
            filters = {
                ".tgz": "gzip",
                ".gz": "gzip",
                ".tbz2": "bzip2",
                ".bz2": "bzip2",
                ".txz": "xz",
                ".xz": "xz",
            }
            if ext in filters:
                modules.append("filter_" + filters[ext])
        for module in modules:
            register = getattr(lib, "archive_read_support_" + module, None)
            if not register:
                raise ValueError(UNAVAILABLE)
            register.argtypes = [C.c_void_p]
            register.restype = C.c_int
            if register(handle) != 0:
                raise ValueError(UNAVAILABLE)
        check(lib, handle, lib.archive_read_open_filename_w(handle, str(path), 131072))
        yield lib, handle
    finally:
        lib.archive_read_free(handle)


def entries(lib, handle, cancel=None, *, metadata=None):
    from comics import MAX_IMAGE, MAX_PAGES, MAX_PAYLOAD, is_picture

    entry = C.c_void_p()
    seen = set()
    total = 0
    for count in range(MAX_ENTRIES + 1):
        if cancel and cancel.is_set():
            raise InterruptedError("已停止漫画转换")
        code = lib.archive_read_next_header(handle, C.byref(entry))
        if code == 1:
            return
        check(lib, handle, code)
        if count >= MAX_ENTRIES:
            raise ValueError("压缩包条目过多，请先分卷")
        if lib.archive_entry_filetype(entry) != 0o100000 or lib.archive_entry_hardlink_w(entry):
            continue
        name = lib.archive_entry_pathname_w(entry)
        if not name:
            raise ValueError("无法识别压缩包内的文件名")
        size = lib.archive_entry_size(entry)
        if size < 0:
            raise ValueError("压缩包中的文件大小未知")
        total += size
        if total > MAX_PAYLOAD:
            raise ValueError("压缩包展开后超过 3 GB，请按卷拆分")
        if metadata is not None:
            limit = metadata.get(name.replace("\\", "/").casefold())
            if limit and 0 < size <= limit and not lib.archive_entry_is_encrypted(entry):
                yield name, size
            continue
        if not is_picture(name):
            continue
        if lib.archive_entry_is_encrypted(entry) > 0:
            raise ValueError("请先解密漫画压缩包")
        if not 0 < size <= MAX_IMAGE:
            raise ValueError("存在空图片或超过 48 MB 的单页")
        if name in seen:
            raise ValueError("压缩包内有重名页面")
        seen.add(name)
        if len(seen) > MAX_PAGES:
            raise ValueError("漫画超过 5000 页，请按卷拆分")
        yield name, size


def cover_files(path, limits):
    """Read a bounded set of optional cover sidecars without extracting pages."""
    with reader(path) as stream:
        archive = PageStream(*stream, None, None)
        for name, size in entries(*stream, metadata=limits):
            with archive.read_page(size) as data:
                yield name, data.read()
            limits.pop(name.replace("\\", "/").casefold(), None)
            if not limits:
                break


def scan(path):
    with reader(path) as stream:
        return list(entries(*stream))


class PageStream:
    """One pass over solid archives. Only out-of-order pages need temporary storage."""

    def __init__(self, lib, handle, scratch, cancel):
        self.lib, self.handle = lib, handle
        self.files = entries(lib, handle, cancel)
        self.scratch = scratch
        self.pending = {}
        self.cancel = cancel

    def read_page(self, size):
        buf = C.create_string_buffer(min(size + 1, 262144))
        data = BytesIO()
        while True:
            if self.cancel and self.cancel.is_set():
                raise InterruptedError("已停止漫画转换")
            length = self.lib.archive_read_data(self.handle, buf, len(buf))
            check(self.lib, self.handle, length)
            if not length:
                break
            if data.tell() + length > size:
                raise ValueError("压缩包图片实际大小异常")
            data.write(buf.raw[:length])
        if data.tell() != size:
            raise ValueError("压缩包图片不完整")
        data.seek(0)
        return data

    def open(self, member):
        if member in self.pending:
            offset, size = self.pending.pop(member)
            self.scratch.seek(offset)
            return BytesIO(self.scratch.read(size))
        for name, size in self.files:
            if name == member:
                return self.read_page(size)
            if self.scratch is not None:
                with self.read_page(size) as page:
                    self.pending[name] = (self.scratch.seek(0, 2), size)
                    self.scratch.write(page.getbuffer())
        raise ValueError("压缩包中找不到所选页面，请重新识别")


@contextmanager
def open_archive(path, cancel=None):
    with reader(path) as stream:
        if cancel is None:
            yield PageStream(*stream, None, None)
        else:
            with tempfile.TemporaryFile() as scratch:
                yield PageStream(*stream, scratch, cancel)
