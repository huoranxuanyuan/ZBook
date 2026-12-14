# SPDX-License-Identifier: AGPL-3.0-only
"""Quiet surfaces, segmented navigation and short explanatory tooltips."""

import tkinter as tk
import appearance as style
from tkinter import font as tkfont


def rounded(canvas, box, radius, **options):
    x, y, right, bottom = box
    r = radius
    return canvas.create_polygon(
        [
            x + r,
            y,
            right - r,
            y,
            right,
            y,
            right,
            y + r,
            right,
            bottom - r,
            right,
            bottom,
            right - r,
            bottom,
            x + r,
            bottom,
            x,
            bottom,
            x,
            bottom - r,
            x,
            y + r,
            x,
            y,
        ],
        smooth=True,
        splinesteps=24,
        **options,
    )


class SegmentedControl(tk.Canvas):
    """Shared switch for tabs, settings and output. Animated track follows logical selection."""

    def __init__(self, parent, labels, command, scale=1):
        self.labels = labels
        self.command = command
        self.scale = scale
        self.selected = 0
        self.disabled = False
        self.hover = None
        self.face = tkfont.Font(parent, font=(style.FONT, 10))
        self.strong = tkfont.Font(parent, font=(style.FONT, 10, "bold"))
        self.inset = round(3 * scale)
        self.widths = [
            max(round(54 * scale), self.strong.measure(label) + round(24 * scale))
            for label in labels
        ]
        self.position = self.bounds(0)
        super().__init__(
            parent,
            width=sum(self.widths) + 2 * self.inset,
            height=round(34 * scale),
            bg=parent.cget("bg"),
            highlightthickness=0,
            bd=0,
            takefocus=True,
            cursor="hand2",
        )
        self.transition = style.Transition(self)
        for event in ("<Configure>", "<FocusIn>", "<FocusOut>"):
            self.bind(event, lambda e: self.draw())
        self.bind("<Button-1>", self.click)
        self.bind("<Motion>", self.motion)
        self.bind("<Leave>", lambda e: self.motion(None))
        self.bind("<Left>", lambda e: self.select(self.selected - 1))
        self.bind("<Right>", lambda e: self.select(self.selected + 1))
        self.bind("<Home>", lambda e: self.select(0))
        self.bind("<End>", lambda e: self.select(len(self.labels) - 1))
        self.draw()

    def destroy(self):
        self.command = None
        super().destroy()

    def bounds(self, index):
        left = self.inset + sum(self.widths[:index])
        return left, left + self.widths[index]

    def hit(self, x):
        for i in range(len(self.labels)):
            if x < self.bounds(i)[1]:
                return i
        return len(self.labels) - 1

    def click(self, event):
        if not self.disabled:
            self.focus_set()
            self.select(self.hit(event.x))
        return "break"

    def motion(self, event):
        hover = self.hit(event.x) if event and not self.disabled else None
        if hover != self.hover:
            self.hover = hover
            self.draw()

    def state(self, states):
        for state in states:
            if state in ("disabled", "!disabled"):
                self.disabled = state == "disabled"
        self.configure(takefocus=not self.disabled, cursor="arrow" if self.disabled else "hand2")
        self.draw()

    def draw(self):
        self.delete("all")
        h = int(self.cget("height"))
        w = int(self.cget("width"))
        s = self.scale
        d = self.inset
        focused = self.focus_get() == self and not self.disabled and self.hover is None
        style.plate(self, "track", (0, 0, w, h), 8 * s, style.TRACK, "#82B3F2" if focused else "")
        left, right = self.position
        style.plate(
            self, "thumb", (left, d, right, h - d + 1), 6 * s, style.PAPER, "#DFE3E9", shadow=True
        )
        for i, label in enumerate(self.labels):
            center = sum(self.bounds(i)) / 2
            count = label[2:].strip() if label.startswith("检查") else ""
            if count.isdecimal():
                label = "检查"
                text = count if int(count) <= 99 else "99+"
                half = (13 if len(text) > 2 else 9) * s
                center -= half + 3 * s
                badge = center + self.face.measure(label) / 2 + 5 * s + half
                style.plate(
                    self,
                    "badge",
                    (badge - half, h / 2 - 8.5 * s, badge + half, h / 2 + 8.5 * s),
                    8.5 * s,
                    "#D7502B",
                )
                self.create_text(
                    badge, h / 2, text=text, font=("Segoe UI", 8, "bold"), fill=style.PAPER
                )
            self.create_text(
                center,
                h / 2,
                text=label,
                font=self.strong if self.selected == i else self.face,
                fill=(
                    "#9CA3AE"
                    if self.disabled
                    else style.BLUE if self.hover == i and self.selected != i else style.INK
                ),
            )

    def position_at(self, index):
        if index == self.selected:
            return
        self.selected = index
        start, end = self.position, self.bounds(index)

        def move(t):
            self.position = tuple(a + (b - a) * t for a, b in zip(start, end))
            self.draw()

        self.transition.run(155, move)

    def select(self, index):
        if not self.disabled:
            index = max(0, min(len(self.labels) - 1, index))
            self.position_at(index)
            self.command(index)
        return "break"


class Tooltip:
    def __init__(self, widget, text, follow=False):
        self.widget = widget
        self.follow = follow
        if follow:
            widget.bind("<Motion>", self.schedule, add="+")
            widget.bind("<MouseWheel>", self.hide, add="+")
        self.text = text
        self.timer = None
        self.window = None
        widget.bind("<Enter>", self.schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<FocusIn>", self.schedule, add="+")
        widget.bind("<FocusOut>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")
        widget.bind("<Destroy>", self.hide, add="+")

    def schedule(self, event=None):
        self.hide()
        self.timer = self.widget._root().after(550, self.show)

    def show(self):
        self.timer = None
        if not self.widget.winfo_exists():
            return
        value = self.text() if callable(self.text) else self.text
        root = self.widget.winfo_toplevel()
        if (
            not value
            or not self.widget.winfo_viewable()
            or self.widget.tk.call("grab", "current", self.widget._w) not in ("", str(root))
        ):
            return
        self.window = tk.Toplevel(self.widget)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.configure(bg=style.LINE)
        tk.Label(
            self.window,
            text=value,
            bg=style.PAPER,
            fg=style.INK,
            font=(style.FONT, 9),
            padx=10,
            pady=6,
            wraplength=max(160, int(root.winfo_width() * 0.56)),
            justify="left",
        ).pack(padx=1, pady=1)
        self.window.update_idletasks()
        if self.follow:
            x, base = self.widget.winfo_pointerxy()
            y = base + 19
        else:
            x, base = self.widget.winfo_rootx(), self.widget.winfo_rooty()
            y = base + self.widget.winfo_height() + 5
        w, h = self.window.winfo_reqwidth(), self.window.winfo_reqheight()
        x = max(root.winfo_rootx(), min(x, root.winfo_rootx() + root.winfo_width() - w))
        if y + h > root.winfo_rooty() + root.winfo_height():
            y = max(root.winfo_rooty(), base - h - 6)
        self.window.geometry(f"+{x}+{y}")
        self.window.deiconify()

    def hide(self, event=None):
        if self.timer is not None:
            try:
                self.widget._root().after_cancel(self.timer)
            except tk.TclError:
                pass
            self.timer = None
        if self.window is not None:
            try:
                self.window.destroy()
            except tk.TclError:
                pass
            self.window = None


class ProgressMeter(tk.Canvas):
    def __init__(self, parent, width=112, scale=1):
        self.value = 0.0
        self.maximum = 100.0
        self.scale = scale
        super().__init__(
            parent,
            width=int(width * scale),
            height=max(5, int(6 * scale)),
            bg="#FFFFFF",
            bd=0,
            highlightthickness=0,
        )
        self.bind("<Configure>", lambda event: self.draw())

    def draw(self):
        self.delete("all")
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        rounded(self, (0, 0, width, height), height / 2, fill="#EDF1F6", outline="")
        fraction = max(0.0, min(1.0, self.value / max(1.0, self.maximum)))
        if fraction:
            rounded(
                self,
                (0, 0, max(height, width * fraction), height),
                height / 2,
                fill="#4D88D6",
                outline="",
            )

    def configure(self, cnf=None, **options):
        changed = False
        for name in ("value", "maximum"):
            if name in options:
                setattr(self, name, float(options.pop(name)))
                changed = True
        result = super().configure(cnf, **options)
        if changed:
            self.draw()
        return result

    config = configure


class FormatSwitch(SegmentedControl):
    def __init__(self, parent, variable, values, scale=1):
        self.variable = variable
        self.values = tuple(values)
        super().__init__(parent, self.values, None, scale)
        self.position_at(self.current())
        self.trace = self.variable.trace_add("write", lambda *_: self.position_at(self.current()))
        self.bind("<Destroy>", self.dispose, add="+")

    def current(self):
        try:
            return self.values.index(self.variable.get())
        except ValueError:
            return 0

    def select(self, index):
        index = max(0, min(len(self.values) - 1, index))
        if not self.disabled and self.variable.get() != self.values[index]:
            self.variable.set(self.values[index])
            self.event_generate("<<FormatChanged>>")
        return "break"

    choose = select

    def step(self, delta):
        return self.select(self.current() + delta)

    def dispose(self, event):
        if event.widget == self:
            self.variable.trace_remove("write", self.trace)


class QuietPanedWindow(tk.PanedWindow):
    """A fine divider over a generous, draggable sash hit area."""

    def __init__(self, parent, scale=1, **options):
        self.scale = scale
        self.hover = False
        self.drag_origin = None
        super().__init__(
            parent,
            orient="horizontal",
            bg="#FFFFFF",
            bd=0,
            sashwidth=max(12, int(12 * scale)),
            sashpad=0,
            sashrelief="flat",
            showhandle=False,
            opaqueresize=True,
            **options,
        )
        self.divider = tk.Canvas(
            self,
            bg="#FFFFFF",
            bd=0,
            highlightthickness=0,
            takefocus=False,
            cursor="sb_h_double_arrow",
        )
        self.divider.bind("<Enter>", lambda event: self.highlight(True))
        self.divider.bind("<Leave>", lambda event: self.highlight(False))
        self.divider.bind("<Configure>", lambda event: self.draw_divider())
        self.divider.bind("<Button-1>", self.press)
        self.divider.bind("<B1-Motion>", self.drag)
        self.divider.bind("<ButtonRelease-1>", self.release)
        self.bind("<Configure>", lambda event: self.after_idle(self.place_divider), add="+")

    def sash_place(self, index, x, y):
        result = super().sash_place(index, x, y)
        self.place_divider()
        return result

    def place_divider(self):
        if len(self.panes()) < 2:
            return
        x, _ = self.sash_coord(0)
        self.divider.place(x=x, y=0, width=int(self.cget("sashwidth")), relheight=1)
        tk.Misc.lift(self.divider)
        self.draw_divider()

    def highlight(self, value):
        self.hover = value
        self.draw_divider()

    def draw_divider(self):
        self.divider.delete("all")
        width = self.divider.winfo_width()
        height = self.divider.winfo_height()
        x = width / 2
        active = self.hover or self.drag_origin is not None
        self.divider.create_line(x, 0, x, height, fill=style.LINE, width=1)
        if not active:
            return
        grip = int(44 * self.scale)
        rounded(
            self.divider,
            (
                x - max(1, self.scale),
                max(3, (height - grip) / 2),
                x + max(1, self.scale),
                min(height - 3, (height + grip) / 2),
            ),
            max(1, self.scale),
            fill="#7E9CC5" if active else "#C9D2DE",
            outline="",
        )

    def press(self, event):
        self.drag_origin = (event.x_root, self.sash_coord(0)[0])
        self.draw_divider()

    def drag(self, event):
        if self.drag_origin is None:
            return
        panes = self.panes()
        minimum = int(self.panecget(panes[0], "minsize"))
        maximum = (
            self.winfo_width()
            - int(self.panecget(panes[1], "minsize"))
            - int(self.cget("sashwidth"))
        )
        position = self.drag_origin[1] + event.x_root - self.drag_origin[0]
        self.sash_place(0, max(minimum, min(maximum, position)), 0)

    def release(self, event):
        self.drag_origin = None
        self.draw_divider()
        self.event_generate("<<SashMoved>>")


class SmoothScrollCanvas(tk.Canvas):
    """Pixel scrolling for settings and image grids, including small touchpad deltas."""

    def __init__(self, parent, **options):
        options.setdefault("yscrollincrement", 1)
        super().__init__(parent, **options)
        self.scale = float(parent.tk.call("tk", "scaling")) / (96 / 72)
        self._timer_owner = self.winfo_toplevel()
        self._scroll_timer = None
        self._scroll_target = None
        self.bind("<MouseWheel>", self.wheel, add="+")
        self.bind("<Destroy>", self._dispose_scroll, add="+")

    def _scroll_metrics(self):
        values = self.tk.splitlist(self.cget("scrollregion"))
        total = (
            max(1, float(values[3]) - float(values[1])) if len(values) == 4 else self.winfo_height()
        )
        maximum = max(0, total - self.winfo_height())
        position = min(maximum, max(0, tk.Canvas.yview(self)[0] * total))
        return total, maximum, position

    def _cancel_scroll(self):
        if self._scroll_timer is not None:
            try:
                self._timer_owner.after_cancel(self._scroll_timer)
            except tk.TclError:
                pass
            self._scroll_timer = None

    def _dispose_scroll(self, event):
        if event.widget == self:
            self._cancel_scroll()

    def yview(self, *args):
        if args:
            self._cancel_scroll()
            self._scroll_target = None
        return tk.Canvas.yview(self, *args)

    def yview_moveto(self, fraction):
        self.yview("moveto", fraction)

    def yview_scroll(self, number, what):
        self.yview("scroll", number, what)

    def wheel(self, event):
        total, maximum, position = self._scroll_metrics()
        origin = position if self._scroll_target is None else self._scroll_target
        self._scroll_target = max(
            0, min(maximum, origin - float(event.delta) / 120 * 44 * self.scale)
        )
        if not style.motion_enabled():
            self.yview_moveto(self._scroll_target / total)
        elif self._scroll_timer is None:
            self._scroll_timer = self._timer_owner.after(12, self._animate_scroll)
        return "break"

    def _animate_scroll(self):
        self._scroll_timer = None
        total, maximum, position = self._scroll_metrics()
        target = max(
            0, min(maximum, self._scroll_target if self._scroll_target is not None else position)
        )
        distance = target - position
        if abs(distance) <= 1:
            tk.Canvas.yview_moveto(self, target / total)
            self._scroll_target = None
            return
        step = distance * 0.45
        if abs(step) < 1:
            step = 1 if step > 0 else -1
        tk.Canvas.yview_moveto(self, (position + step) / total)
        self._scroll_timer = self._timer_owner.after(12, self._animate_scroll)
