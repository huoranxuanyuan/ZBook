# SPDX-License-Identifier: AGPL-3.0-only
"""Transactional settings and parent-relative placement for ZBook."""

from pathlib import Path
import os
import sys
import queue
import threading
import updater
import ctypes
from ctypes import wintypes
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from encoder_trust import approve, find_converter, identity
from branding import APP_NAME, VERSION_LABEL, AUTHOR
from reading_style import LINE_HEIGHT, PARAGRAPH_GAP
from ui_widgets import SlimScrollbar, SoftButton
from layout_widgets import SmoothScrollCanvas, SegmentedControl
from appearance import INK, MUTED, CHROME, LINE
from comics import DEVICES, DIRECTIONS

from chapter_rules import RULES, SUPPLEMENT, SupplementalChapters, editable_rules
from core import ENCODINGS, import_recognition
from safe_regex import HeadingPattern

COVER_STYLES = {"现代青绿": "modern", "暖调暮橙": "warm"}


def work_area(parent):
    try:

        class MonitorInfo(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user = ctypes.windll.user32
        user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user.MonitorFromWindow.restype = wintypes.HANDLE
        user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
        user.GetMonitorInfoW.restype = wintypes.BOOL
        monitor = user.MonitorFromWindow(parent.winfo_id(), 2)
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            rect = info.rcWork
            return rect.left, rect.top, rect.right, rect.bottom
    except AttributeError, OSError:
        pass
    return 0, 0, parent.winfo_screenwidth(), parent.winfo_screenheight()


def centered_geometry(parent, width, height, area=None):
    left, top, right, bottom = area or work_area(parent)
    width = min(int(width), max(320, right - left - 32))
    height = min(int(height), max(300, bottom - top - 32))
    x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
    x = max(left, min(x, right - width))
    y = max(top, min(y, bottom - height))
    return width, height, x, y


def validate_converter(value):
    value = value.strip()
    if not value:
        return ""
    path = Path(value)
    if not path.is_file():
        raise ValueError("编码器文件不存在，请重新选择或使用内置编码器。")
    if path.name.lower() not in (
        "kindling.exe",
        "kindling-cli-windows.exe",
        "kindlegen.exe",
        "ebook-convert.exe",
    ):
        raise ValueError("请选择 kindling.exe、kindlegen.exe 或 Calibre 的 ebook-convert.exe。")
    return str(path.resolve())


class SettingsDialog:
    def __init__(self, ui, show=True):
        self.ui = ui
        current = ui.current_job()
        current_comic = current and current.kind == "comic"
        self.scale = ui.ui_scale
        self.window = tk.Toplevel(ui.root)
        win = self.window
        win.withdraw()
        win.title("ZBook 设置")
        win.configure(bg="#FFFFFF")
        win.transient(ui.root)
        initial = import_recognition(ui.settings)
        self.encoding = tk.StringVar(win, value=initial["encoding"])
        self.rule = tk.StringVar(win, value=initial["rule"])
        self.regex = tk.StringVar(win, value=initial["custom_regex"])
        self.line_height = tk.StringVar(win, value=ui.line_height.get())
        self.gap = tk.StringVar(win, value=ui.gap.get())
        self.auto_cover = tk.BooleanVar(win, value=ui.auto_cover.get())
        self.device = tk.StringVar(win, value=DEVICES[ui.settings["device"]][0])
        self.direction = tk.StringVar(win, value=DIRECTIONS[ui.settings["direction"]])
        self.selected_encoder = None
        self.converter = tk.StringVar(win, value=ui.converter.get())
        style = ui.settings.get("cover_style", "modern")
        self.cover_style = tk.StringVar(
            win,
            value=next(
                (name for name, value in COVER_STYLES.items() if value == style), "现代青绿"
            ),
        )
        self.engine_text = tk.StringVar(win)
        self.controls = {}
        self.help_labels = []
        header = tk.Frame(win, bg="#FFFFFF")
        inset = round(20 * self.scale)
        header.pack(fill="x", padx=inset, pady=(inset, round(12 * self.scale)))
        tk.Label(
            header, text="设置", bg="#FFFFFF", fg=INK, font=("Microsoft YaHei UI", 17, "bold")
        ).pack(anchor="w")
        footer = tk.Frame(win, bg=CHROME, padx=inset, pady=round(12 * self.scale))
        footer.pack(side="bottom", fill="x")
        tk.Frame(win, height=1, bg=LINE).pack(side="bottom", fill="x")
        self.apply_button = ui.button(
            footer, "保存设置", self.apply, pack={"side": "right"}, managed=False, primary=True
        )
        self.cancel_button = ui.button(
            footer, "取消", self.cancel, pack={"side": "right", "padx": (0, 8)}, managed=False
        )
        self.sections = ("分章识别", "阅读排版", "封面与联网", "设备与漫画", "更新与高级")
        self.tabs = SegmentedControl(win, self.sections, self.switch_section, self.scale)
        self.tabs.pack(anchor="w", padx=inset, pady=(0, round(6 * self.scale)))
        container = tk.Frame(win, bg="#FFFFFF")
        container.pack(fill="both", expand=True, padx=inset)
        container.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)
        self.canvas = SmoothScrollCanvas(
            container, bg="#FFFFFF", highlightthickness=0, width=1, height=1
        )
        scroll = SlimScrollbar(container, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.body = tk.Frame(self.canvas, bg="#FFFFFF")
        self.body.columnconfigure(1, weight=1)
        self.body_window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind(
            "<Configure>", lambda event: self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        )
        self.canvas.bind("<Configure>", self.resize)
        win.bind("<MouseWheel>", self.canvas.wheel)
        row = 0
        self.starts = [row]
        self.section(row, "书籍识别")
        row += 1
        self.hint(row, "新书自动使用。已导入的书请点“重新识别”。")
        row += 1
        self.controls["encoding"] = self.combo(row, "TXT 编码", self.encoding, ENCODINGS)
        row += 1
        self.controls["rule"] = self.combo(row, "章节规则", self.rule, RULES)
        row += 1
        self.controls["regex"] = self.entry(row, "自定义正则", self.regex)
        row += 1
        self.hint(
            row,
            "输入正则可补充分章规则。仅按正则分章时，选择“自定义正则”。",
        )
        row += 1
        self.rules_button = SoftButton(self.body, text="编辑共用补充规则", command=self.edit_rules)
        self.rules_button.grid(row=row, column=0, columnspan=2, sticky="w", pady=(2, 6))
        row += 1
        self.regex_trace = self.regex.trace_add("write", self.pattern_edited)
        self.starts.append(row)
        self.section(row, "阅读排版")
        row += 1
        self.controls["line_height"] = self.entry(row, "行距（倍）", self.line_height)
        row += 1
        self.controls["gap"] = self.entry(row, "段距（em）", self.gap)
        row += 1
        self.reset_button = SoftButton(self.body, text="恢复默认排版", command=self.reset_reading)
        self.reset_button.grid(row=row, column=1, sticky="w", pady=5)
        row += 1
        self.starts.append(row)
        self.section(row, "小说封面")
        row += 1
        self.controls["cover_style"] = self.combo(
            row, "文字封面", self.cover_style, tuple(COVER_STYLES)
        )
        row += 1
        self.controls["auto_cover"] = ttk.Checkbutton(
            self.body, text="转换时自动搜索缺失的小说封面", variable=self.auto_cover
        )
        self.controls["auto_cover"].grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 4))
        row += 1
        self.hint(
            row,
            "搜索会向书籍和图片网站发送书名、作者，不上传正文。",
        )
        row += 1
        self.section(row, "漫画封面")
        row += 1
        self.hint(row, "批量搜索保留自选封面。版本不确定时，在“检查”中选图。")
        row += 1
        self.hint(row, "EH 按编号或作品名搜索。部分网络需开启系统代理。")
        row += 1
        self.hint(row, "普通漫画按书名在 MangaDex、Bangumi 和 Jikan 搜索。")
        row += 1
        self.starts.append(row)
        self.section(row, "漫画设备与翻页")
        row += 1
        self.hint(row, "新漫画自动使用。已导入的漫画请点“重新识别”。")
        row += 1
        self.controls["device"] = self.combo(
            row, "设备预设", self.device, tuple(v[0] for v in DEVICES.values())
        )
        row += 1
        self.controls["direction"] = self.combo(
            row, "翻页方向", self.direction, tuple(DIRECTIONS.values())
        )
        row += 1
        self.hint(
            row,
            "大图按屏幕等比缩小。保留原始尺寸请选择“通用”。",
        )
        row += 1
        self.hint(
            row,
            "翻页方向不改变图片顺序。",
        )
        row += 1
        self.starts.append(row)
        self.section(row, "GitHub 在线更新")
        row += 1
        self.updating = False
        self.available = None
        self.update_info = tk.StringVar(win, value=f"当前 {VERSION_LABEL} · 仅接收 GitHub 正式版")
        update_row = tk.Frame(self.body, bg="#FFFFFF")
        update_row.grid(row=row, column=0, columnspan=2, sticky="ew")
        self.update_button = ui.button(
            update_row, "检查更新", self.check_update, managed=False, pack={"side": "right"}
        )
        desc = tk.Label(
            update_row,
            textvariable=self.update_info,
            bg="#FFFFFF",
            fg="#41546B",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            justify="left",
            wraplength=int(405 * self.scale),
        )
        desc.pack(side="left", fill="x", expand=True)
        row += 1
        self.hint(row, "更新后仍从原位置启动，保留设置和旧版备份。")
        row += 1
        self.section(row, "MOBI 编码器")
        row += 1
        self.engine_label = tk.Label(
            self.body,
            textvariable=self.engine_text,
            bg="#FFFFFF",
            fg="#67778D",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            justify="left",
        )
        self.engine_label.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.help_labels.append(self.engine_label)
        row += 1
        engine_actions = tk.Frame(self.body, bg="#FFFFFF")
        engine_actions.grid(row=row, column=0, columnspan=2, sticky="ew")
        self.external_button = ui.button(
            engine_actions, "选择外部编码器", self.choose_external, managed=False
        )
        self.builtin_button = ui.button(
            engine_actions, "使用内置编码器", self.use_builtin, managed=False
        )
        self.converter.trace_add("write", lambda *args: self.refresh_engine())
        self.refresh_engine()
        row += 1
        self.section(row, "关于 ZBook")
        row += 1
        self.hint(row, f"{APP_NAME} {VERSION_LABEL} · 作者 {AUTHOR}")
        row += 1
        self.hint(row, "原创部分采用 AGPL-3.0-only。第三方署名见 THIRD_PARTY_NOTICES.md。")
        row += 1
        self.starts.append(row)
        self.rows = [(int(w.grid_info()["row"]), w) for w in self.body.grid_slaves()]
        self.select_section("设备与漫画" if current_comic else "分章识别")
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        win.bind("<Escape>", lambda event: self.cancel())
        ui.root.update_idletasks()
        self.placement = centered_geometry(
            ui.root,
            int(660 * self.scale),
            min(int(545 * self.scale), ui.root.winfo_screenheight() - 90),
        )
        width, height, x, y = self.placement
        win.geometry(f"{width}x{height}{x:+d}{y:+d}")
        if show:
            win.deiconify()
            win.update_idletasks()
            win.grab_set()
            win.lift()
            win.focus_set()

    def check_update(self):
        if self.updating or self.ui.busy:
            return
        version = self.available
        if version:
            if not getattr(sys, "frozen", False):
                self.update_info.set("请从独立运行版 ZBook.exe 安装更新。")
                return
            if not messagebox.askokcancel(
                "更新 ZBook",
                f"安装正式版 {version} 并重新启动？程序将替换原位置的 ZBook.exe。\n\n更新会清空待转换列表并放弃未应用的设置。请先完成当前转换。",
                parent=self.window,
            ):
                return
        self.updating = True
        self.update_info.set("正在下载并验证签名…" if version else "正在检查 GitHub 正式版…")
        for control in (self.update_button, self.cancel_button, self.apply_button):
            control.state(["disabled"])
        result = queue.Queue()

        def run():
            try:
                result.put(updater.stage(version, sys.executable) if version else updater.latest())
            except Exception as error:
                result.put(error)

        def finish():
            try:
                value = result.get_nowait()
            except queue.Empty:
                self.window.after(120, finish)
                return
            self.updating = False
            for control in (self.update_button, self.cancel_button, self.apply_button):
                control.state(["!disabled"])
            try:
                if isinstance(value, Exception):
                    raise value
                if version:
                    if self.ui.busy:
                        raise ValueError("有任务正在运行，请结束任务后重试")
                    updater.launch_update(value, version)
                    self.cancel()
                    self.ui.close()
                elif updater.newer(value):
                    self.available = value
                    self.update_button.configure(text="下载并重启")
                    self.update_info.set(f"当前 {VERSION_LABEL} · 可更新到正式版 {value}")
                else:
                    self.update_info.set(f"当前 {VERSION_LABEL} · GitHub 正式版 {value}，无需更新")
            except Exception as exc:
                self.available = None
                self.update_button.configure(text="重新检查")
                detail = (
                    str(exc)[:70]
                    if isinstance(exc, ValueError)
                    else "请检查网络、代理设置和程序目录写入权限"
                )
                self.update_info.set(f"更新未完成，已保留原程序。{detail}")

        threading.Thread(target=run, daemon=True).start()
        self.window.after(120, finish)

    def switch_section(self, index):
        for row, widget in self.rows:
            if self.starts[index] <= row < self.starts[index + 1]:
                widget.grid()
            else:
                widget.grid_remove()
        self.canvas.yview_moveto(0)

    def select_section(self, name):
        self.tabs.select(self.sections.index(name))

    def section(self, row, text):
        tk.Label(
            self.body,
            text=text,
            bg="#FFFFFF",
            fg="#34465F",
            font=("Microsoft YaHei UI", 10, "bold"),
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(16 if row else 0, 9))

    def hint(self, row, text):
        label = tk.Label(
            self.body,
            text=text,
            bg="#FFFFFF",
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
            justify="left",
            anchor="w",
            wraplength=int(540 * self.scale),
        )
        label.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.help_labels.append(label)

    def entry(self, row, label, variable):
        tk.Label(
            self.body,
            text=label,
            bg="#FFFFFF",
            fg="#62728A",
            font=("Microsoft YaHei UI", 10),
            width=12,
            anchor="w",
        ).grid(row=row, column=0, sticky="w", pady=5)
        widget = ttk.Entry(self.body, textvariable=variable, width=1)
        widget.grid(row=row, column=1, sticky="ew", pady=5, padx=(0, 8))
        return widget

    def combo(self, row, label, variable, values):
        tk.Label(
            self.body,
            text=label,
            bg="#FFFFFF",
            fg="#62728A",
            font=("Microsoft YaHei UI", 10),
            width=12,
            anchor="w",
        ).grid(row=row, column=0, sticky="w", pady=5)
        widget = ttk.Combobox(
            self.body, textvariable=variable, values=values, state="readonly", width=1
        )
        widget.grid(row=row, column=1, sticky="ew", pady=5, padx=(0, 8))
        return widget

    def resize(self, event):
        self.canvas.itemconfigure(self.body_window, width=event.width)
        for label in self.help_labels:
            label.configure(wraplength=max(80, event.width - int(12 * self.scale)))

    def edit_rules(self):
        try:
            os.startfile(str(editable_rules()))
        except OSError as exc:
            messagebox.showerror("无法打开补充规则", str(exc), parent=self.window)

    def recognition_values(self):
        return {
            "encoding": self.encoding.get(),
            "rule": self.rule.get(),
            "custom_regex": self.regex.get(),
        }

    def pattern_edited(self, *_):
        if self.regex.get().strip() and self.rule.get() not in (SUPPLEMENT, "自定义正则"):
            self.rule.set(SUPPLEMENT)

    def reset_reading(self):
        self.line_height.set(f"{LINE_HEIGHT:g}")
        self.gap.set(f"{PARAGRAPH_GAP:g}")

    def refresh_engine(self):
        value = self.converter.get().strip()
        if value:
            path = Path(value)
            if path.is_file() and path.name.lower() in (
                "kindling.exe",
                "kindling-cli-windows.exe",
                "kindlegen.exe",
                "ebook-convert.exe",
            ):
                self.engine_text.set(
                    (
                        "外部 Kindling"
                        if "kindling" in path.name.lower()
                        else (
                            "外部 KindleGen"
                            if path.name.lower() == "kindlegen.exe"
                            else "外部 Calibre"
                        )
                    )
                    + "\n"
                    + str(path)
                )
            else:
                self.engine_text.set("外部编码器路径已失效，请重新选择或恢复内置。")
        else:
            try:
                engine = find_converter("")
            except OSError, ValueError:
                engine = ""
            self.engine_text.set(
                "当前使用内置 Kindling（MOBI7 + KF8）"
                if engine and Path(engine).name.lower() == "kindling.exe"
                else "内置编码器缺失或校验失败，请重新解压或选择外部编码器"
            )

    def choose_external(self):
        path = filedialog.askopenfilename(
            title="选择 Kindling / KindleGen / Calibre 编码器",
            parent=self.window,
            filetypes=[("电子书编码器", "*.exe")],
        )
        if not path:
            return
        try:
            value = validate_converter(path)
            self.selected_encoder = identity(value)
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法使用编码器", str(exc), parent=self.window)
            return
        self.converter.set(value)

    def use_builtin(self):
        self.selected_encoder = None
        self.converter.set("")

    def apply(self):
        if self.updating:
            return False
        try:
            try:
                line_height = float(self.line_height.get())
                gap = float(self.gap.get())
            except (ValueError, TypeError) as exc:
                raise ValueError("行距和段距请输入有效数字。") from exc
            if not 0.9 <= line_height <= 3 or not 0 <= gap <= 3:
                raise ValueError("行距需为 0.9～3，段距需为 0～3。")
            if self.rule.get() == "自定义正则":
                if not self.regex.get().strip():
                    raise ValueError("请填写自定义章节正则。")
                HeadingPattern(self.regex.get())
            if self.rule.get() == SUPPLEMENT:
                SupplementalChapters(self.regex.get())
            converter = validate_converter(self.converter.get())
            if converter:
                if self.selected_encoder and self.selected_encoder["path"] == converter:
                    approve(self.selected_encoder)
                else:
                    find_converter(converter)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("设置未保存", str(exc), parent=self.window)
            return False
        previous = self.ui.settings.copy()
        controls = (self.ui.line_height, self.ui.gap, self.ui.auto_cover, self.ui.converter)
        values = [control.get() for control in controls]
        self.ui.settings["import_recognition"] = self.recognition_values()
        self.ui.line_height.set(f"{line_height:g}")
        self.ui.gap.set(f"{gap:g}")
        self.ui.auto_cover.set(self.auto_cover.get())
        self.ui.converter.set(converter)
        self.ui.settings["cover_style"] = COVER_STYLES[self.cover_style.get()]
        device = next(k for k, v in DEVICES.items() if v[0] == self.device.get())
        direction = next(k for k, v in DIRECTIONS.items() if v == self.direction.get())
        self.ui.settings.update(device=device, direction=direction)
        if self.ui.persist() is False:
            self.ui.settings.clear()
            self.ui.settings.update(previous)
            for control, value in zip(controls, values):
                control.set(value)
            messagebox.showerror(
                "设置未保存",
                "无法写入偏好设置，请检查配置目录的写入权限后重试。",
                parent=self.window,
            )
            return False
        self.ui.preview_cover()
        changed = (
            import_recognition(previous) != self.recognition_values()
            or previous.get("device") != device
            or previous.get("direction") != direction
        )
        if changed and self.ui.jobs:
            self.ui.status.set("默认设置已保存，点“重新识别”可用于当前书籍。")
        self.cancel()
        return True

    def cancel(self):
        if self.updating:
            return
        if not self.window.winfo_exists():
            return
        if self.window.grab_current() is self.window:
            self.window.grab_release()
        self.regex.trace_remove("write", self.regex_trace)
        self.window.destroy()


def show_settings(ui):
    if ui.busy:
        return
    previous = getattr(ui, "settings_dialog", None)
    if previous is not None and previous.window.winfo_exists():
        previous.window.lift()
        previous.window.focus_set()
        return previous
    ui.settings_dialog = SettingsDialog(ui)
    return ui.settings_dialog
