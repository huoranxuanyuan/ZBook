# SPDX-License-Identifier: AGPL-3.0-only
"""Shared desktop palette, line icons and short, interruptible transitions."""

import ctypes
import time
from functools import lru_cache
from PIL import Image, ImageDraw, ImageTk

PAPER = "#FFFFFF"
CHROME = "#FAFBFD"
SHELF = "#F3F5F8"
INK = "#20242C"
MUTED = "#676E7B"
LINE = "#DFE2E7"
TRACK = "#EDF0F4"
PICKED = "#DCEAFF"
BLUE = "#0169D6"
ACTION = "#0671EA"
FONT = "Microsoft YaHei UI"


def motion_enabled():
    try:
        enabled = ctypes.c_int()
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
        return not ok or bool(enabled.value)
    except AttributeError, OSError:
        return True


class Transition:
    """Only paint moves. Commands, focus and the controls' values change immediately."""

    def __init__(self, widget):
        self.widget = widget
        self.timer = None
        widget.bind("<Destroy>", self.cancel, add="+")

    def cancel(self, event=None):
        if self.timer is not None and (event is None or event.widget == self.widget):
            self.widget._root().after_cancel(self.timer)
            self.timer = None
        if event is not None and event.widget is self.widget:
            self.widget = None

    def run(self, duration, paint):
        self.cancel()
        if not self.widget.winfo_ismapped() or not motion_enabled():
            paint(1)
            return
        start = time.monotonic()

        def frame():
            self.timer = None
            fraction = min(1, (time.monotonic() - start) * 1000 / duration)
            paint(1 - (1 - fraction) ** 3)
            if fraction < 1:
                self.timer = self.widget._root().after(16, frame)

        frame()


def blend(one, two, t):
    return "#" + "".join(
        f"{round(int(one[i:i+2],16)*(1-t) + int(two[i:i+2],16)*t):02x}" for i in (1, 3, 5)
    )


# Original paths on a 20-unit grid. Render once per size and tint with smooth edges.
_PATHS = {
    "folder": ((2, 16, 2, 4, 8, 4, 10, 6, 18, 6, 18, 16, 2, 16), (2, 8, 18, 8)),
    "picture": (
        (6, 2, 17, 2, 17, 14, 6, 14, 6, 2),
        (3, 6, 3, 17, 14, 17),
        (6, 12, 10, 8, 12, 10, 14, 8, 17, 11),
    ),
    "document": (
        (11, 17, 4, 17, 4, 2, 12, 2, 16, 6, 16, 10),
        (12, 2, 12, 6, 16, 6),
        (12, 14.5, 18, 14.5),
        (15, 11.5, 15, 17.5),
    ),
    "down": ((5, 8, 10, 13, 15, 8),),
    "left": ((12.5, 5, 7.5, 10, 12.5, 15),),
    "right": ((7.5, 5, 12.5, 10, 7.5, 15),),
    "edit": (
        (10, 4, 3, 4, 3, 17, 16, 17, 16, 10),
        (7, 13, 8, 9.5, 15.5, 2, 18, 4.5, 10.5, 12, 7, 13),
    ),
    "cover": (
        (9, 3, 2, 3, 2, 17, 16, 17, 16, 11),
        (2, 14, 7, 9, 10, 12, 13, 9, 16, 12),
        (12, 5, 18, 5),
        (15, 2, 15, 8),
    ),
    "play": ((5, 3, 17, 10, 5, 17, 5, 3),),
    "remove": (
        (3, 6, 17, 6),
        (6, 6, 6, 16, 7, 17, 13, 17, 14, 16, 14, 6),
        (8, 6, 8, 3, 12, 3, 12, 6),
        (9, 9, 9, 14),
        (11, 9, 11, 14),
    ),
    "clear": ((2, 5, 17, 5), (2, 10, 9, 10), (2, 15, 9, 15), (12, 10, 18, 16), (12, 16, 18, 10)),
    "warn": ((2, 17, 10, 3, 18, 17, 2, 17), (10, 8, 10, 11), (10, 14, 10, 14.1)),
    "check": ((4, 10, 8, 14, 16, 6),),
    "archive": (
        (4, 17, 4, 2, 12, 2, 16, 6, 16, 17, 4, 17),
        (12, 2, 12, 6, 16, 6),
        (8, 3, 8, 8),
        (7, 11, 9, 11, 9, 14, 7, 14, 7, 11),
    ),
    "join": (
        (3, 3, 3, 14, 5, 16, 8, 16),
        (3, 6, 8, 6),
        (9, 3, 17, 3, 17, 8, 9, 8, 9, 3),
        (9, 12, 17, 12, 17, 17, 9, 17, 9, 12),
    ),
    "sort": ((5, 17, 5, 3), (2, 6, 5, 3, 8, 6), (15, 3, 15, 17), (12, 14, 15, 17, 18, 14)),
    "reload": (
        (3, 4, 3, 9, 8, 9),
        (3, 9, 4, 6, 7, 4, 11, 3.5, 15, 5, 17, 9, 16, 14, 13, 16, 9, 17, 5, 15),
    ),
    "device": ((4, 2, 16, 2, 16, 18, 4, 18, 4, 2), (9, 15, 11, 15)),
    "settings": (
        (
            8,
            2,
            12,
            2,
            12.6,
            4.4,
            14,
            5.2,
            16.5,
            4.7,
            18,
            8,
            16.2,
            9.5,
            16.2,
            11,
            18,
            12.5,
            16.2,
            15.5,
            14,
            15,
            12.6,
            15.8,
            12,
            18,
            8,
            18,
            7.3,
            15.8,
            6,
            15,
            3.6,
            15.6,
            2,
            12.5,
            3.7,
            11,
            3.7,
            9,
            2,
            7.5,
            3.6,
            4.6,
            6,
            5.2,
            7.3,
            4.4,
            8,
            2,
        ),
    ),
}


@lru_cache(maxsize=160)
def _raster(name, size, color):
    s = 4
    image = Image.new("RGBA", (20 * s, 20 * s))
    pen = ImageDraw.Draw(image)
    for path in _PATHS[name]:
        points = [round(x * s) for x in path]
        pen.line(points, fill=color, width=7, joint="curve")
        for x, y in (points[:2], points[-2:]):
            pen.ellipse((x - 3, y - 3, x + 3, y + 3), fill=color)
    if name == "settings":
        pen.ellipse((27, 27, 53, 53), outline=color, width=7)
    if name in ("picture", "cover"):
        x = 36 if name == "picture" else 22
        pen.ellipse(
            (x - 5, 16 if name == "picture" else 20, x + 5, 26 if name == "picture" else 30),
            fill=color,
        )
    return image.resize((size, size), Image.Resampling.LANCZOS)


def icon(widget, name, color=INK, size=16):
    root = widget._root()
    scale = float(root.tk.call("tk", "scaling")) / (96 / 72)
    cache = root.__dict__.setdefault("_line_icons", {})
    key = name, max(8, round(size * scale)), color
    if key not in cache:
        cache[key] = ImageTk.PhotoImage(_raster(*key), master=root)
    return cache[key]


def plate(canvas, slot, box, radius, fill, edge="", *, shadow=False, side=""):
    """Cache the last, antialiased surface per control and role, never per frame."""
    left, top, right, bottom = map(round, box)
    w, h = right - left, bottom - top
    if min(w, h) < 2:
        return
    r = round(min(w / 2, h / 2, radius))
    key = (w, h, r, fill, edge, shadow, side)
    plates = canvas.__dict__.setdefault("_plates", {})
    if slot not in plates or plates[slot][0] != key:
        factor = 3
        image = Image.new("RGBA", (w * factor, h * factor))
        pen = ImageDraw.Draw(image)
        cut = round(r * factor)
        x = -cut if side == "last" else 0
        end = w * factor - 1 + (cut if side == "first" else 0)
        base = h * factor - 1
        if shadow:
            pen.rounded_rectangle((x, factor, end, base), radius=cut, fill="#19375C22")
            base -= factor
        pen.rounded_rectangle(
            (x, 0, end, base), radius=cut, fill=fill, outline=edge or None, width=factor
        )
        if side == "last":
            pen.line((1, 1, 1, base), fill=edge, width=factor)
        photo = ImageTk.PhotoImage(image.resize((w, h), Image.Resampling.LANCZOS), master=canvas)
        plates[slot] = (key, photo)
    return canvas.create_image(left, top, anchor="nw", image=plates[slot][1])


def install_inputs(root, style, scale):
    """Keep ttk editing, selection and IME handling, style the existing native controls."""
    if "ZBook.field" in style.element_names():
        return

    def surface(color, check=False):
        side = round((15 if check else 24) * scale)
        radius = round((3 if check else 6) * scale)
        border = round(1.25 * scale)
        image = Image.new("RGBA", (side * 3, side * 3))
        pen = ImageDraw.Draw(image)
        active = check and color == ACTION
        pen.rounded_rectangle(
            (0, 0, side * 3 - 1, side * 3 - 1),
            radius=radius * 3,
            outline=color,
            width=border * 3,
            fill=ACTION if active else PAPER,
        )
        if active:
            mark = _raster("check", side * 3, PAPER)
            image.alpha_composite(mark)
        return ImageTk.PhotoImage(image.resize((side, side), Image.Resampling.LANCZOS), master=root)

    normal, focus, empty, checked = (
        surface(LINE),
        surface("#74ACF2"),
        surface("#9098A4", True),
        surface(ACTION, True),
    )
    root._root()._input_images = normal, focus, empty, checked
    style.element_create(
        "ZBook.field", "image", normal, ("focus", focus), border=round(7 * scale), sticky="nsew"
    )
    style.element_create(
        "ZBook.indicator",
        "image",
        empty,
        ("selected", checked),
        sticky="w",
        width=round(20 * scale),
    )
    style.element_create(
        "ZBook.downarrow",
        "image",
        icon(root, "down", MUTED, 15),
        sticky="w",
        width=round(22 * scale),
    )
    for name in ("TCombobox", "TEntry"):
        layout = style.layout(name)
        field = layout[-1][1]
        if name == "TCombobox":
            field["children"].insert(0, ("ZBook.downarrow", {"side": "right", "sticky": "ns"}))
        style.layout(name, [("ZBook.field", field)])
        style.configure(
            name,
            padding=(round(4 * scale), round(1 * scale)),
            foreground=INK,
            fieldbackground=PAPER,
        )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", PAPER)],
        selectbackground=[("readonly", PAPER)],
        selectforeground=[("readonly", INK)],
    )
    layout = style.layout("TCheckbutton")
    layout[0][1]["children"][0] = ("ZBook.indicator", {"side": "left", "sticky": ""})
    style.layout("TCheckbutton", layout)
    style.configure("TCheckbutton", background=PAPER, focuscolor=BLUE, foreground=INK)
    style.map("TCheckbutton", background=[("active", PAPER)])
