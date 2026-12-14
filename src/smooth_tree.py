# SPDX-License-Identifier: AGPL-3.0-only
"""Pixel-scrolled, virtual tree rows backed by Tk's standard tree data model."""

import math
import appearance as theme

import tkinter as tk
from tkinter import ttk, font as tkfont
from functools import lru_cache


class PixelTreeview(tk.Canvas):
    def __init__(
        self,
        parent,
        columns=(),
        displaycolumns=None,
        show="tree",
        selectmode="browse",
        style="Treeview",
        height=1,
        **options,
    ):
        self.scale = float(parent.tk.call("tk", "scaling")) / (96 / 72)
        self.books = style == "Books.Treeview"
        self.headers = "headings" in show
        self.row_height = max(1, int((68 if self.books else 37) * self.scale))
        self.issues = set()
        self.hovered = None
        self.header_height = int(47 * self.scale) if self.headers else 0
        self.offset = 0.0
        self.target = 0.0
        self.animation = None
        self.redraw = None
        self._pending_see = None
        self._visible = None
        self._indices = {}
        self._scroll_command = None
        self._tag_styles = {}
        super().__init__(
            parent,
            width=1,
            height=max(1, height * self.row_height),
            bg=theme.SHELF if self.books else theme.PAPER,
            bd=0,
            highlightthickness=0,
            takefocus=True,
            **options,
        )
        args = dict(columns=columns, show=show, selectmode=selectmode, style=style)
        if displaycolumns is not None:
            args["displaycolumns"] = displaycolumns
        self._timer_owner = self.winfo_toplevel()
        self.model = ttk.Treeview(
            parent, **args
        )  # Unmanaged data model, outside the Canvas clipping region.
        self.bind("<Motion>", self.hover_row, add="+")
        self.bind("<Leave>", lambda event: self.hover_row(), add="+")
        self.face = tkfont.Font(self, font=("Microsoft YaHei UI", 10))
        self.small = tkfont.Font(self, font=("Microsoft YaHei UI", 9))
        self.bold = tkfont.Font(self, font=("Microsoft YaHei UI", 10, "bold"))
        self._fit = lru_cache(maxsize=768)(self._fit_text)
        # App bindings run first, then internal behavior, just like ttk's class bindings.
        self._event_tag = "PixelTree:" + str(self)
        tags = self.bindtags()
        self.bindtags((tags[0], self._event_tag) + tags[1:])
        events = {
            "<Configure>": self._resize,
            "<Button-1>": self._click,
            "<Double-Button-1>": lambda event: "break",
            "<MouseWheel>": self.wheel,
            "<Button-4>": lambda event: self._wheel_steps(-1),
            "<Button-5>": lambda event: self._wheel_steps(1),
            "<Up>": lambda event: self._navigate(-1),
            "<Down>": lambda event: self._navigate(1),
            "<Home>": lambda event: self._navigate("home"),
            "<End>": lambda event: self._navigate("end"),
            "<Prior>": lambda event: self._navigate(
                -max(1, int(self.viewport() / self.row_height))
            ),
            "<Next>": lambda event: self._navigate(max(1, int(self.viewport() / self.row_height))),
            "<Left>": lambda event: self._branch(False),
            "<Right>": lambda event: self._branch(True),
            "<Return>": lambda event: self._activate(),
            "<space>": lambda event: self._activate(),
        }
        for sequence, callback in events.items():
            self.bind_class(self._event_tag, sequence, callback)
        self.bind("<Destroy>", self._dispose, add="+")

    def _dispose(self, event):
        if event.widget != self:
            return
        for token in (self.redraw, self.animation):
            if token is not None:
                try:
                    self._timer_owner.after_cancel(token)
                except tk.TclError:
                    pass
        self._fit.cache_clear()

    def configure(self, cnf=None, **options):
        if "yscrollcommand" in options:
            self._scroll_command = options.pop("yscrollcommand")
        result = super().configure(cnf, **options)
        if hasattr(self, "model"):
            self._schedule()
        return result

    config = configure

    def _schedule(self, structure=False):
        if structure:
            self._visible = None
        if self.redraw is None:
            self.redraw = self._timer_owner.after_idle(self._draw)

    def _rows(self):
        if self._visible is None:
            rows = []
            stack = [(item, 0) for item in reversed(self.model.get_children(""))]
            while stack:
                item, depth = stack.pop()
                rows.append((item, depth))
                if self.model.item(item, "open"):
                    stack.extend(
                        (child, depth + 1) for child in reversed(self.model.get_children(item))
                    )
            self._visible = rows
            self._indices = {item: index for index, (item, _) in enumerate(rows)}
        return self._visible

    def insert(self, parent, index, iid=None, **options):
        result = self.model.insert(parent, index, iid=iid, **options)
        self._schedule(True)
        return result

    def delete(self, *items):
        if items:
            self.model.delete(*items)
            self._schedule(True)

    def get_children(self, item=""):
        return self.model.get_children(item)

    def exists(self, item):
        return self.model.exists(item)

    def parent(self, item):
        return self.model.parent(item)

    def item(self, item, option=None, **options):
        result = self.model.item(item, option, **options)
        if options:
            self._schedule("open" in options)
        return result

    def set(self, item, column=None, value=None):
        result = self.model.set(item, column, value)
        if value is not None:
            self._schedule()
        return result

    def column(self, column, option=None, **options):
        result = self.model.column(column, option, **options)
        if options:
            self._schedule()
        return result

    def heading(self, column, option=None, **options):
        result = self.model.heading(column, option, **options)
        if options:
            self._schedule()
        return result

    def tag_configure(self, tagname, option=None, **options):
        result = self.model.tag_configure(tagname, option, **options)
        if options:
            self._tag_styles.setdefault(tagname, {}).update(options)
            self._schedule()
        return result

    def selection(self):
        return self.model.selection()

    def selection_set(self, *items):
        before = self.model.selection()
        self.model.selection_set(*items)
        self._schedule()
        if self.model.selection() != before:
            self.event_generate("<<TreeviewSelect>>", when="tail")

    def focus(self, item=None):
        return self.model.focus(item)

    def viewport(self):
        return max(1, self.winfo_height() - self.header_height)

    def _limit(self):
        return max(0, len(self._rows()) * self.row_height - self.viewport())

    def _resize(self, event):
        self.offset = min(self.offset, self._limit())
        self.target = min(self.target, self._limit())
        self._schedule()
        if self._pending_see is not None and self.winfo_height() > self.header_height + 1:
            item = self._pending_see
            self._pending_see = None
            if self.exists(item):
                self.see(item)

    def _cancel_animation(self):
        if self.animation is not None:
            self._timer_owner.after_cancel(self.animation)
            self.animation = None

    def _move(self, value, animate=False):
        self.target = max(0.0, min(self._limit(), float(value)))
        if animate and theme.motion_enabled():
            if self.animation is None:
                self.animation = self._timer_owner.after(12, self._tick)
        else:
            self._cancel_animation()
            self.offset = self.target
            self._schedule()

    def _tick(self):
        self.animation = None
        distance = self.target - self.offset
        self.offset = self.target if abs(distance) < 0.3 else self.offset + distance * 0.42
        self._schedule()
        if self.offset != self.target:
            self.animation = self._timer_owner.after(12, self._tick)

    def _wheel_steps(self, steps):
        self._move(self.target + steps * max(18 * self.scale, self.row_height * 0.55), True)
        return "break"

    def wheel(self, event):
        return self._wheel_steps(-float(event.delta) / 120)

    def yview(self, *args):
        total = max(1, len(self._rows()) * self.row_height)
        if not args:
            return min(1, self.offset / total), min(1, (self.offset + self.viewport()) / total)
        if args[0] == "moveto":
            self._move(float(args[1]) * total)
        elif args[0] == "scroll":
            amount = float(args[1])
            step = (
                self.viewport() * 0.9
                if args[2] == "pages"
                else max(18 * self.scale, self.row_height * 0.55)
            )
            self._move(self.offset + amount * step)

    def yview_moveto(self, fraction):
        self.yview("moveto", fraction)

    def yview_scroll(self, number, what):
        self.yview("scroll", number, what)

    def see(self, item):
        if self.winfo_height() <= self.header_height + 1:
            self._pending_see = item
            return
        parent = self.model.parent(item)
        while parent:
            self.model.item(parent, open=True)
            parent = self.model.parent(parent)
        self._visible = None
        self._rows()
        index = self._indices.get(item)
        if index is None:
            return
        top = index * self.row_height
        bottom = top + self.row_height
        if top < self.offset:
            self._move(top)
        elif bottom > self.offset + self.viewport():
            self._move(bottom - self.viewport())

    def bbox(self, item, column=None):
        self._rows()
        index = self._indices.get(item)
        if index is None:
            return ""
        y = self.header_height + index * self.row_height - self.offset
        if y + self.row_height <= self.header_height or y >= self.winfo_height():
            return ""
        return (0, round(y), self.winfo_width(), self.row_height)

    def identify_row(self, y):
        if y < self.header_height:
            return ""
        rows = self._rows()
        index = math.floor((y - self.header_height + self.offset) / self.row_height)
        return rows[index][0] if 0 <= index < len(rows) else ""

    def _click(self, event):
        self.focus_set()
        item = self.identify_row(event.y)
        if not item:
            return
        self.focus(item)
        self.selection_set(item)
        if self.model.get_children(item):
            self.item(item, open=not self.model.item(item, "open"))

    def _navigate(self, delta):
        rows = self._rows()
        if not rows:
            return "break"
        index = self._indices.get(self.focus(), -1)
        index = (
            0
            if delta == "home"
            else len(rows) - 1 if delta == "end" else max(0, min(len(rows) - 1, index + delta))
        )
        item = rows[index][0]
        self.focus(item)
        self.selection_set(item)
        self.see(item)
        return "break"

    def _branch(self, opened):
        item = self.focus()
        if not item:
            return "break"
        if self.get_children(item):
            self.item(item, open=opened)
        elif not opened:
            parent = self.parent(item)
            if parent:
                self.focus(parent)
                self.selection_set(parent)
                self.see(parent)
        return "break"

    def _activate(self):
        item = self.focus()
        if item and self.get_children(item):
            self.item(item, open=not self.item(item, "open"))
        return "break"

    def _fit_text(self, text, width, bold=False, small=False):
        face = self.small if small else self.bold if bold else self.face
        if face.measure(text) <= width:
            return text
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if face.measure(text[:middle] + "…") <= width:
                low = middle
            else:
                high = middle - 1
        return text[:low] + "…" if width > face.measure("…") else ""

    def mark_issues(self, ids):
        if ids != self.issues:
            self.issues = ids
            self._schedule()

    def hover_row(self, event=None):
        item = self.identify_row(event.y) if event else None
        if item != self.hovered:
            self.hovered = item
            self._schedule()

    def _shelf_entry(self, item, data, mid, width, active):
        s = self.scale
        lines = data["text"].split("\n", 1)
        title = lines[0].lstrip("☑☐ ").strip()
        detail = lines[1].strip() if len(lines) > 1 else ""
        checked = data["text"].startswith("☑")
        fill = theme.BLUE if checked else theme.PAPER
        theme.plate(
            self,
            ("check", checked),
            (16 * s, mid - 6.5 * s, 29 * s, mid + 6.5 * s),
            2.5 * s,
            fill,
            theme.BLUE if checked else "#959EAB",
        )
        if checked:
            self.create_image(22.5 * s, mid, image=theme.icon(self, "check", theme.PAPER, 14))
        if data.get("image"):
            self.create_image(38 * s, mid, image=data["image"][0], anchor="w", tags=("book-cover",))
        left = 84 * s
        alert = item in self.issues
        available = max(0, round(width - left - (33 if alert else 14) * s))
        self.create_text(
            left,
            mid - 11 * s,
            text=self._fit(title, available, bold=True),
            font=self.bold,
            fill=theme.INK,
            anchor="w",
        )
        self.create_text(
            left,
            mid + 11 * s,
            text=self._fit(detail, available, small=True),
            font=self.small,
            fill="#51647B" if active else theme.MUTED,
            anchor="w",
        )
        if alert:
            self.create_image(
                width - 17 * s, mid, image=theme.icon(self, "warn", "#BC5512", 16), tags=("issue",)
            )

    def _chapter_entry(self, item, depth, data, mid, width, active):
        s = self.scale
        bold = active or bool(set(data["tags"]) & {"full", "volume"})
        x = (23 + depth * 14) * s
        if self.get_children(item):
            self.create_image(
                x, mid, image=theme.icon(self, "down" if data["open"] else "right", theme.MUTED, 14)
            )
        else:
            x -= 11 * s
        left = x + 12 * s
        values = data["values"]
        suffix = str(values[0]) if values and values[0] != "—" else ""
        tail = self.small.measure(suffix) + 23 * s
        self.create_text(
            left,
            mid,
            text=self._fit(data["text"], max(0, int(width - left - tail)), bold),
            font=self.bold if bold else self.face,
            fill=theme.INK,
            anchor="w",
        )
        if suffix:
            self.create_text(
                width - 10 * s,
                mid,
                text=suffix,
                font=self.small,
                fill=theme.BLUE if active else theme.MUTED,
                anchor="e",
            )

    def _draw(self):
        self.redraw = None
        tk.Canvas.delete(self, "all")
        rows = self._rows()
        self.offset = min(self.offset, self._limit())
        self.target = min(self.target, self._limit())
        width = self.winfo_width()
        selected = set(self.selection())
        first = max(0, int(self.offset / self.row_height))
        last = min(len(rows), math.ceil((self.offset + self.viewport()) / self.row_height) + 1)
        s = self.scale
        for index in range(first, last):
            item, depth = rows[index]
            data = self.model.item(item)
            top = self.header_height + index * self.row_height - self.offset
            bottom = top + self.row_height
            active = item in selected
            if active or item == self.hovered:
                fill = (
                    (theme.PICKED if self.books else theme.TRACK)
                    if active
                    else ("#E9EDF2" if self.books else "#F6F8FB")
                )
                x = round((10 if self.books else 7) * s)
                theme.plate(
                    self, ("row", active), (x, top + s, width - 2 * s, bottom - s), 8 * s, fill
                )
                if active and not self.books:
                    self.create_line(
                        x + 2 * s,
                        top + 6 * s,
                        x + 2 * s,
                        bottom - 6 * s,
                        width=max(3, round(3 * s)),
                        fill=theme.BLUE,
                        capstyle="round",
                    )
            mid = (top + bottom) / 2
            if self.books:
                self._shelf_entry(item, data, mid, width, active)
            else:
                self._chapter_entry(item, depth, data, mid, width, active)
        if self.headers:
            self.create_rectangle(0, 0, width, self.header_height, fill=theme.PAPER, outline="")
            self.create_text(
                16 * s,
                self.header_height / 2,
                text=self.model.heading("#0", "text"),
                font=self.bold,
                fill=theme.MUTED,
                anchor="w",
            )
            columns = self.model["columns"]
            if columns:
                self.create_text(
                    width - 10 * s,
                    self.header_height / 2,
                    text=self.model.heading(columns[0], "text"),
                    font=self.small,
                    fill=theme.MUTED,
                    anchor="e",
                )
        if self._scroll_command:
            self._scroll_command(*self.yview())
