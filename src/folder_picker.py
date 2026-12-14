# SPDX-License-Identifier: AGPL-3.0-only
"""Windows Shell folder selection for both comic import commands."""

from contextlib import contextmanager
import ctypes as ct
from uuid import UUID


def _call(interface, index, *args):
    """Call a COM vtable entry using explicitly sized ctypes arguments."""
    table = ct.cast(interface, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    method = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *(type(a) for a in args))(table[index])
    result = method(interface, *args)
    if result < 0:
        raise OSError(result, "Windows 文件夹选择失败")


@contextmanager
def _owned():
    ptr = ct.c_void_p()
    try:
        yield ptr
    finally:
        if ptr.value:
            _call(ptr, 2)  # IUnknown.Release


def _selected(dialog, ole):
    with _owned() as items:
        _call(dialog, 27, ct.pointer(items))  # IFileOpenDialog.GetResults
        count = ct.c_uint()
        _call(items, 7, ct.pointer(count))  # IShellItemArray.GetCount
        paths = []
        for i in range(count.value):
            with _owned() as item:
                _call(items, 8, ct.c_uint(i), ct.pointer(item))
                text = ct.c_void_p()
                try:
                    # IShellItem.GetDisplayName(SIGDN_FILESYSPATH)
                    _call(item, 5, ct.c_uint(0x80058000), ct.pointer(text))
                    if text.value:
                        paths.append(ct.wstring_at(text))
                finally:
                    if text.value:
                        ole.CoTaskMemFree(text)
        return paths


def choose_folders(root, title):
    """Use the native multiselect dialog. Cancel leaves the queue unchanged."""
    ole = ct.WinDLL("ole32")
    clsid = ct.create_string_buffer(UUID("dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7").bytes_le)
    iid = ct.create_string_buffer(UUID("d57c7288-d4ad-4768-be02-9d969532d960").bytes_le)
    init = ole.CoInitializeEx(None, 2)  # apartment-threaded
    if init < 0:
        raise OSError(init, "无法初始化文件夹选择窗口")
    try:
        with _owned() as dialog:
            result = ole.CoCreateInstance(clsid, None, 1, iid, ct.byref(dialog))
            if result < 0:
                raise OSError(result, "无法创建文件夹选择窗口")
            flags = ct.c_uint()
            _call(dialog, 10, ct.pointer(flags))
            # PICKFOLDERS, FORCEFILESYSTEM, ALLOWMULTISELECT, PATHMUSTEXIST, NOCHANGEDIR
            flags.value |= 0x20 | 0x40 | 0x200 | 0x800 | 0x08
            _call(dialog, 9, flags)
            _call(dialog, 17, ct.c_wchar_p(title))
            _call(dialog, 18, ct.c_wchar_p("导入"))
            try:
                _call(dialog, 3, ct.c_void_p(int(root.wm_frame(), 0)))
            except OSError as exc:
                if exc.errno == -2147023673:  # HRESULT_FROM_WIN32(ERROR_CANCELLED)
                    return []
                raise
            return _selected(dialog, ole)
    finally:
        ole.CoUninitialize()
