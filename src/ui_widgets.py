# SPDX-License-Identifier: AGPL-3.0-only
"""Small native Windows drop bridge and rounded Tk buttons; no Qt/web runtime."""

import os, ctypes as C
import queue
import logging
from ctypes import wintypes as W
import tkinter as tk
from tkinter import font as tkfont


import appearance as style


class SoftButton(tk.Canvas):
    """Shared control surface. Keep the full label even for icon-only actions."""

    def __init__(
        self,
        parent,
        text="",
        command=None,
        primary=False,
        width=None,
        height=36,
        icon="",
        variant="outline",
        icon_only=False,
        chevron=False,
        **kw,
    ):
        self.icon = icon
        self.label = text
        self.command = command
        self.primary = primary
        self.variant = variant
        self.icon_only = icon_only
        self.chevron = chevron
        self.disabled = self.hover = self.pressed = False
        self.tint = 0.0
        self.scale = s = float(parent.tk.call("tk", "scaling")) / (96 / 72)
        self.face = tkfont.Font(parent, font=(style.FONT, 10))
        space = 22 + 22 * bool(icon) + 17 * chevron
        self._width = (
            round(width * s)
            if width
            else max(round(70 * s), self.face.measure(text) + round(space * s))
        )
        super().__init__(
            parent,
            width=self._width,
            height=round(height * s),
            bg=(
                parent.cget("background")
                if isinstance(parent, (tk.Frame, tk.Tk, tk.Toplevel))
                else style.PAPER
            ),
            highlightthickness=0,
            bd=0,
            takefocus=True,
            **kw,
        )
        self.transition = style.Transition(self)
        for event in ("<Configure>", "<FocusIn>", "<FocusOut>"):
            self.bind(event, lambda e: self.draw())
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<Button-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Return>", self._key)
        self.bind("<space>", self._key)
        self.draw()

    def destroy(self):
        self.command = None
        super().destroy()

    def _key(self, event):
        self.invoke()
        return "break"

    def _press(self, event):
        if not self.disabled:
            self.focus_set()
            self.pressed = True
            self.draw()

    def _release(self, event):
        pressed, self.pressed = self.pressed, False
        self.draw()
        if pressed and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()

    def _hover(self, value):
        self.hover = value
        if self.disabled:
            return
        start = self.tint

        def paint(t):
            self.tint = start + (float(value) - start) * t
            self.draw()

        self.transition.run(105, paint)

    def draw(self):
        self.delete("all")
        w = self.winfo_width() if self.winfo_width() > 1 else self._width
        h = self.winfo_height() if self.winfo_height() > 1 else int(super().cget("height"))
        s = self.scale
        ghost = self.variant in ("ghost", "link", "subtle")
        if self.primary:
            bg, over, down, fg = style.ACTION, "#065DC8", "#0754B6", style.PAPER
        else:
            bg = self.cget("bg") if ghost else style.PAPER
            over, down = ("#E7EBF1" if ghost else "#F2F5F9"), style.PICKED
            fg = {"link": style.BLUE, "subtle": style.MUTED}.get(self.variant, style.INK)
        fill = down if self.pressed and self.hover else style.blend(bg, over, self.tint)
        if self.disabled:
            fg = style.PAPER if self.primary else "#969DA8"
            fill = "#86B5EC" if self.primary else bg
        focused = self.focus_get() == self and not self.disabled and not self.hover
        edge = "#75A9EF" if focused else ("" if self.primary or ghost else style.LINE)
        radius = round(7 * s)
        if not ghost or fill.lower() != bg.lower() or focused:
            style.plate(
                self,
                "surface",
                (0, 1, w, h - 1),
                radius,
                fill,
                edge,
                shadow=not ghost and not self.primary,
                side=self.variant,
            )
        label = "" if self.icon_only else self.label
        content = self.face.measure(label)
        leading = round((22 if label else 16) * s) if self.icon else 0
        trailing = round(17 * s) if self.chevron else 0
        x = (w - content - leading - trailing) / 2
        y = round(h / 2 - 0.5)
        if self.icon:
            self.create_image(x + 8 * s, y, image=style.icon(self, self.icon, fg))
        if label:
            self.create_text(x + leading + content / 2, y, text=label, fill=fg, font=self.face)
        if self.chevron:
            self.create_image(w - x - 6 * s, y, image=style.icon(self, "down", fg, 13))
        super().configure(cursor="arrow" if self.disabled else "hand2", takefocus=not self.disabled)

    def invoke(self):
        if not self.disabled and self.command:
            return self.command()

    def state(self, states):
        was_disabled = self.disabled
        for state in states:
            if state == "disabled":
                self.disabled = True
            elif state == "!disabled":
                self.disabled = False
        if was_disabled != self.disabled:
            self.transition.cancel()
            self.pressed = False
            self.tint = float(self.hover and not self.disabled)
            self.draw()

    def configure(self, cnf=None, **kw):
        redraw = "text" in kw or "state" in kw
        if "text" in kw:
            self.label = kw.pop("text")
        if "state" in kw:
            self.disabled = kw.pop("state") == "disabled"
        result = super().configure(cnf, **kw)
        if hasattr(self, "label") and redraw:
            self.draw()
        return result

    config = configure

    def cget(self, key):
        return self.label if key == "text" else super().cget(key)


class SlimScrollbar(tk.Canvas):
    """Quiet scroll rail with an always reserved width and a draggable thumb."""

    def __init__(self, parent, command=None, **kw):
        self.scale = float(parent.tk.call("tk", "scaling")) / (96 / 72)
        self.command = command
        self.first = 0.0
        self.last = 1.0
        self.drag_origin = None
        self.hover = False
        super().__init__(
            parent,
            width=max(10, int(12 * self.scale)),
            height=1,
            bg="#ffffff",
            highlightthickness=0,
            bd=0,
            takefocus=False,
            **kw,
        )
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<Button-1>", self.press)
        self.bind("<B1-Motion>", self.drag)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<MouseWheel>", self.wheel)

    def set(self, first, last):
        self.first = max(0.0, min(1.0, float(first)))
        self.last = max(self.first, min(1.0, float(last)))
        self.draw()

    def get(self):
        return self.first, self.last

    def _hover(self, value):
        self.hover = value
        self.draw()

    def geometry_values(self):
        inset = max(2, int(3 * self.scale))
        track = max(1, self.winfo_height() - 2 * inset)
        span = self.last - self.first
        size = min(track, max(int(28 * self.scale), track * span))
        travel = track - size
        top = inset + (travel * self.first / (1 - span) if span < 1 else 0)
        return inset, track, size, travel, top

    def draw(self):
        self.delete("all")
        if self.last - self.first >= 0.9999:
            return
        inset, track, size, travel, top = self.geometry_values()
        w = self.winfo_width()
        x = max(3, w * 0.3)
        right = w - x
        r = min((right - x) / 2, size / 2)
        fill = "#999fa9" if self.hover or self.drag_origin else "#c7cbd2"
        self.create_rectangle(x, top + r, right, top + size - r, fill=fill, outline="")
        self.create_oval(x, top, right, top + 2 * r, fill=fill, outline="")
        self.create_oval(x, top + size - 2 * r, right, top + size, fill=fill, outline="")

    def press(self, event):
        if not self.command or self.last - self.first >= 1:
            return
        _, _, size, _, top = self.geometry_values()
        if top <= event.y <= top + size:
            self.drag_origin = (event.y, self.first)
        else:
            self.command("scroll", -1 if event.y < top else 1, "pages")
        self.draw()

    def drag(self, event):
        if self.drag_origin is None or not self.command:
            return
        _, _, _, travel, _ = self.geometry_values()
        span = self.last - self.first
        fraction = self.drag_origin[1] + (event.y - self.drag_origin[0]) * max(0.0, 1 - span) / max(
            1, travel
        )
        self.command("moveto", max(0.0, min(1 - span, fraction)))

    def release(self, event):
        self.drag_origin = None
        self.draw()

    def wheel(self, event):
        target = getattr(self.command, "__self__", None)
        if target is not None and hasattr(target, "wheel"):
            return target.wheel(event)
        if self.command:
            self.command(
                "scroll",
                (
                    -int(event.delta / 120)
                    if abs(event.delta) >= 120
                    else (-1 if event.delta > 0 else 1)
                ),
                "units",
            )
        return "break"


class NativeFileDrop:
    """Queue WM_DROPFILES without entering Tcl from a native WNDPROC callback."""

    MAX_FILES = 50
    POLL_MS = 40

    def __init__(self, root, widgets, on_files, on_limit=None):
        self.root = root
        self.hooks = []
        self.on_files = on_files
        self.on_limit = on_limit
        self.pending = queue.Queue(maxsize=8)
        self.closed = False
        self.poll_id = None
        if os.name != "nt":
            return
        self.user = C.WinDLL("user32", use_last_error=True)
        self.shell = C.WinDLL("shell32", use_last_error=True)
        self.shell.DragAcceptFiles.argtypes = [W.HWND, W.BOOL]
        self.shell.DragAcceptFiles.restype = None
        self.shell.DragQueryFileW.argtypes = [W.HANDLE, W.UINT, W.LPWSTR, W.UINT]
        self.shell.DragQueryFileW.restype = W.UINT
        self.shell.DragFinish.argtypes = [W.HANDLE]
        self.shell.DragFinish.restype = None
        self.user.IsWindow.argtypes = [W.HWND]
        self.user.IsWindow.restype = W.BOOL
        self.proc_type = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        self.set_proc = (
            self.user.SetWindowLongPtrW if C.sizeof(C.c_void_p) == 8 else self.user.SetWindowLongW
        )
        self.set_proc.argtypes = [W.HWND, C.c_int, C.c_void_p]
        self.set_proc.restype = C.c_void_p
        self.user.CallWindowProcW.argtypes = [C.c_void_p, W.HWND, W.UINT, W.WPARAM, W.LPARAM]
        self.user.CallWindowProcW.restype = C.c_ssize_t
        root.update_idletasks()
        # Register only the supplied drop surfaces, never the root or its wrapper.
        for handle in dict.fromkeys(int(widget.winfo_id()) for widget in widgets):
            self.install(handle)
        self.root.bind("<Destroy>", self._destroy, add="+")
        self.poll_id = self.root.after(self.POLL_MS, self._poll)

    def _enqueue(self, kind, value=None):
        if self.closed:
            return
        try:
            self.pending.put_nowait((kind, value))
        except queue.Full:
            pass  # Keep native callbacks bounded when drops arrive repeatedly.

    def _receive(self, handle):
        # No Tk calls here, including after(), event_generate(), or winfo_*().
        try:
            if self.closed:
                return
            count = self.shell.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
            if count > self.MAX_FILES:
                self._enqueue("limit")
                return
            paths = []
            for index in range(count):
                length = self.shell.DragQueryFileW(handle, index, None, 0)
                if not 0 < length <= 32767:
                    raise ValueError("拖入文件的路径无效或过长")
                buffer = C.create_unicode_buffer(length + 1)
                copied = self.shell.DragQueryFileW(handle, index, buffer, length + 1)
                if copied != length:
                    raise ValueError("未能读取完整的拖入文件路径")
                paths.append(buffer.value)
            if paths:
                self._enqueue("files", paths)
        except Exception as exc:
            self._enqueue("error", str(exc))
        finally:
            self.shell.DragFinish(handle)

    def install(self, handle):
        original = [None]

        @self.proc_type
        def proc(hwnd, msg, wparam, lparam):
            if msg == 0x0233:
                self._receive(wparam)
                return 0
            return self.user.CallWindowProcW(original[0], hwnd, msg, wparam, lparam)

        C.set_last_error(0)
        old = self.set_proc(handle, -4, C.cast(proc, C.c_void_p))
        original[0] = old
        if not old and C.get_last_error():
            raise C.WinError(C.get_last_error())
        self.shell.DragAcceptFiles(handle, True)
        self.hooks.append((handle, old, proc))

    def _poll(self):
        self.poll_id = None
        if self.closed:
            return
        try:
            for _ in range(4):
                try:
                    kind, value = self.pending.get_nowait()
                except queue.Empty:
                    break
                try:
                    if kind == "files":
                        self.on_files(value)
                    elif kind == "limit" and self.on_limit is not None:
                        self.on_limit()
                    elif kind == "error":
                        logging.getLogger(__name__).warning("读取拖入文件失败：%s", value)
                except Exception:
                    logging.getLogger(__name__).exception("处理拖入文件失败")
        finally:
            if not self.closed:
                self.poll_id = self.root.after(self.POLL_MS, self._poll)

    def _destroy(self, event):
        if event.widget is self.root:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.poll_id is not None:
            try:
                self.root.after_cancel(self.poll_id)
            except tk.TclError:
                pass
            self.poll_id = None
        for handle, old, proc in self.hooks:
            if self.user.IsWindow(handle):
                self.shell.DragAcceptFiles(handle, False)
                self.set_proc(handle, -4, C.c_void_p(old))
        # Retain callback references until the bridge itself is released, even
        # if close() runs while an original window procedure is still unwinding.
