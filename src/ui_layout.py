# SPDX-License-Identifier: AGPL-3.0-only
"""ZBook workspace: book queue, outline and reading preview."""

import tkinter as tk
import desktop
from tkinter import ttk
from PIL import Image, ImageTk
from branding import APP_NAME, VERSION_LABEL, application_icon, brand_mark
from ui_widgets import SoftButton, SlimScrollbar, NativeFileDrop
from smooth_tree import PixelTreeview
from layout_widgets import (
    SegmentedControl,
    Tooltip,
    ProgressMeter,
    FormatSwitch,
    QuietPanedWindow,
)

from appearance import CHROME as BG, INK, MUTED, SHELF, LINE, FONT, install_inputs


def build_ui(self):
    root = self.root
    scale = float(root.tk.call("tk", "scaling")) / (96 / 72)
    self.ui_scale = scale
    root.title(f"{APP_NAME} {VERSION_LABEL}")
    self.branding_icons = [
        ImageTk.PhotoImage(application_icon(size), master=root)
        for size in (16, 20, 24, 32, 40, 48, 64, 96, 128)
    ]
    root.iconphoto(True, *self.branding_icons)
    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    width = min(int(1360 * scale), screen_w - 72)
    height = min(int(810 * scale), screen_h - 90)
    self.compact = height / scale < 740
    self.cover_preview_size = (
        int((100 if self.compact else 112) * scale),
        int((150 if self.compact else 168) * scale),
    )
    root.geometry(f"{width}x{height}+{max(0,(screen_w-width)//2)}+{max(0,(screen_h-height)//2-32)}")
    root.minsize(int(1024 * scale), int(640 * scale))
    root.configure(bg=BG)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=("Microsoft YaHei UI", 10), background="#FFFFFF", foreground=INK)
    style.configure("TFrame", background="#FFFFFF")
    style.configure("TLabel", background="#FFFFFF")
    install_inputs(root, style, scale)
    style.configure(
        "Treeview",
        rowheight=int(34 * scale),
        background="#FFFFFF",
        fieldbackground="#FFFFFF",
        borderwidth=0,
        font=("Microsoft YaHei UI", 10),
    )
    style.configure(
        "Books.Treeview",
        rowheight=int(70 * scale),
        background="#FFFFFF",
        fieldbackground="#FFFFFF",
        font=("Microsoft YaHei UI", 10),
    )
    style.map(
        "Treeview", background=[("selected", "#EBF2FC")], foreground=[("selected", "#235DAB")]
    )
    style.configure(
        "Treeview.Heading",
        background="#F7F8FA",
        foreground="#58657A",
        font=("Microsoft YaHei UI", 9),
        padding=(8, 7),
        borderwidth=0,
        relief="flat",
    )
    style.layout(
        "Treeview",
        [
            (
                "Treeview.field",
                {
                    "sticky": "nswe",
                    "children": [
                        (
                            "Treeview.padding",
                            {
                                "sticky": "nswe",
                                "children": [("Treeview.treearea", {"sticky": "nswe"})],
                            },
                        )
                    ],
                },
            )
        ],
    )
    style.configure(
        "TProgressbar",
        background="#3679D5",
        troughcolor="#EDF1F7",
        borderwidth=0,
        lightcolor="#3679D5",
        darkcolor="#3679D5",
    )

    header = tk.Frame(root, bg=BG)
    header.pack(fill="x", padx=int(14 * scale), pady=int(11 * scale))
    tk.Frame(root, bg=LINE, height=1).pack(fill="x")
    mark_size = max(24, int(28 * scale))
    self.header_brand_icon = ImageTk.PhotoImage(brand_mark(mark_size), master=root)
    self.header_brand_label = tk.Label(header, image=self.header_brand_icon, bg=BG)
    self.header_brand_label.pack(side="left", padx=(0, int(10 * scale)))
    desktop.toolbar(self, header)

    footer = tk.Frame(root, bg=BG)
    tk.Frame(footer, bg=LINE, height=1).pack(fill="x")
    footer.pack(side="bottom", fill="x")
    self.output = tk.StringVar(value=self.settings["output"])
    self.converter = tk.StringVar(value=self.settings["converter"])
    self.epub = tk.BooleanVar(value=self.settings["epub"])
    self.mobi = tk.BooleanVar(value=self.settings["mobi"])
    self.auto_cover = tk.BooleanVar(value=self.settings["auto_cover"])
    self.line_height = tk.StringVar(value=self.settings["line_height"])
    self.gap = tk.StringVar(value=self.settings["paragraph_gap"])
    lower = tk.Frame(footer, bg=BG)
    lower.pack(fill="x", padx=round(15 * scale), pady=round(11 * scale))
    destination = tk.Frame(lower, bg=BG)
    destination.grid(row=0, column=0, sticky="ew", padx=(0, round(12 * scale)))
    lower.columnconfigure(0, weight=4, uniform="footer")
    desktop.destination(self, destination)
    self.format_choice = tk.StringVar(value="EPUB" if self.epub.get() else "MOBI")
    self.format_control = FormatSwitch(lower, self.format_choice, ("EPUB", "MOBI"), scale=scale)
    self.format_control.grid(row=0, column=4, padx=int(12 * scale))
    self.controls.append(self.format_control)

    def switch_format(event=None):
        self.epub.set(self.format_choice.get() == "EPUB")
        self.mobi.set(not self.epub.get())
        self.persist()

    self.format_control.bind("<<FormatChanged>>", switch_format)
    self.progress_box = progress_box = tk.Frame(lower, bg=BG)
    progress_box.grid(row=0, column=1, padx=round(8 * scale))
    progress_box.grid_remove()
    progress_head = tk.Frame(progress_box, bg=BG)
    progress_head.pack(fill="x", pady=(0, round(4 * scale)))
    self.progress_phase = tk.StringVar(value="待转换")
    self.progress_percent = tk.StringVar(value="0%")
    tk.Label(
        progress_head,
        textvariable=self.progress_phase,
        bg=BG,
        fg=MUTED,
        font=("Microsoft YaHei UI", 8),
        anchor="w",
    ).pack(side="left")
    tk.Label(
        progress_head,
        textvariable=self.progress_percent,
        bg=BG,
        fg="#637189",
        font=("Microsoft YaHei UI", 8),
        anchor="e",
    ).pack(side="right")
    self.progress = ProgressMeter(progress_box, width=112, scale=scale)
    self.progress.configure(bg=BG)
    self.progress.pack(fill="x")
    self.status = tk.StringVar()
    lower.columnconfigure(2, weight=3, uniform="footer")
    self.status_label = tk.Label(
        lower, textvariable=self.status, bg=BG, fg=MUTED, font=(FONT, 9), width=1, anchor="w"
    )
    self.status_label.grid(row=0, column=2, sticky="ew")
    desktop.elide(self.status_label, self.status)
    self.status_tip = Tooltip(self.status_label, self.status.get)
    desktop.status_feedback(self)
    self.stop_button = SoftButton(lower, text="停止", command=self.stop, width=62)
    self.stop_button.grid(row=0, column=3, padx=int(10 * scale))
    self.stop_button.state(["disabled"])
    self.start_button = SoftButton(
        lower, text="开始转换", command=self.start, primary=True, icon="play", width=158, height=37
    )
    self.start_button.grid(row=0, column=5)

    main = tk.Frame(root, bg=LINE)
    main.pack(fill="both", expand=True)
    main.rowconfigure(0, weight=1)
    main.columnconfigure(1, weight=1)
    self.sidebar_surface = tk.Frame(main, bg=SHELF, width=round(264 * scale))
    self.sidebar_surface.grid(row=0, column=0, sticky="nsew", padx=(0, 1))
    self.sidebar_surface.grid_propagate(False)
    self.sidebar_surface.rowconfigure(0, weight=1)
    self.sidebar_surface.columnconfigure(0, weight=1)
    sidebar = self.sidebar = tk.Frame(self.sidebar_surface, bg=SHELF)
    sidebar.grid(row=0, column=0, sticky="nsew")

    def resize_side(e):
        width = round(max(240 * scale, min(e.width * 0.24, 268 * scale)))
        if int(self.sidebar_surface.cget("width")) != width:
            self.sidebar_surface.configure(width=width)

    main.bind("<Configure>", resize_side)
    sidebar.columnconfigure(0, weight=1)
    sidebar.rowconfigure(2, weight=1)
    heading = tk.Frame(sidebar, bg=SHELF)
    heading.grid(row=0, column=0, sticky="ew", pady=round(10 * scale), padx=round(15 * scale))
    list_name = tk.StringVar(value="待转换   0")
    tk.Label(heading, textvariable=list_name, bg=SHELF, fg=MUTED, font=(FONT, 10, "bold")).pack(
        side="left"
    )
    self.summary = tk.StringVar(value="0 本")

    self.queue_notice = tk.StringVar(value="")
    self.queue_notice_label = tk.Label(
        sidebar,
        textvariable=self.queue_notice,
        bg=SHELF,
        fg=MUTED,
        font=("Microsoft YaHei UI", 9),
    )
    queuebox = tk.Frame(sidebar, bg=SHELF)
    queuebox.grid(row=2, column=0, sticky="nsew")
    queuebox.rowconfigure(0, weight=1)
    queuebox.columnconfigure(0, weight=1)
    cols = ("check", "title", "author", "chapters", "status", "cover")
    self.tree = PixelTreeview(
        queuebox,
        columns=cols,
        displaycolumns=(),
        show="tree",
        selectmode="browse",
        style="Books.Treeview",
        height=1,
    )
    self.tree.column("#0", width=int(240 * scale), minwidth=40, stretch=True)
    self.tree.grid(row=0, column=0, sticky="nsew")
    self.queue_scroll = SlimScrollbar(queuebox, command=self.tree.yview)
    self.queue_scroll.configure(bg=SHELF, width=round(9 * scale))
    self.queue_scroll.grid(row=0, column=1, sticky="ns")
    self.tree.configure(yscrollcommand=self.queue_scroll.set)
    self.tree.bind("<Double-Button-1>", self.on_queue_double_click)
    self.tree.bind("<<TreeviewSelect>>", self.on_select)
    self.tree.bind("<Button-1>", self.on_queue_click)
    self.tree.bind("<Button-3>", self.queue_menu)

    def book_hint():
        row = self.tree.hovered
        if row and self.tree.exists(row):
            values = self.tree.item(row, "values")
            if values:
                return f"{values[1]}\n{values[5]}"
        return ""

    self.book_hint = Tooltip(self.tree, book_hint, follow=True)
    self.empty_queue = tk.Label(
        queuebox,
        text="将文件或文件夹拖到这里\n\nTXT · Word · PDF · EPUB · MOBI\n图片文件夹 · ZIP · RAR · 7Z",
        bg=SHELF,
        fg=MUTED,
        font=(FONT, 9),
        justify="center",
    )
    self.empty_queue.place(relx=0.5, rely=0.44, anchor="center")
    tk.Frame(sidebar, height=1, bg=LINE).grid(row=3, column=0, sticky="ew", padx=round(12 * scale))
    selection = tk.Frame(sidebar, bg=SHELF)
    selection.grid(row=4, column=0, sticky="ew", padx=round(10 * scale), pady=round(9 * scale))
    for index in range(2):
        selection.columnconfigure(index, weight=1, uniform="actions")
    self.select_all_button = SoftButton(
        heading, text="全选", command=self.select_all, width=42, height=27, variant="link"
    )
    self.select_none_button = SoftButton(
        heading, text="取消全选", command=self.select_none, width=70, height=27, variant="link"
    )
    self.select_none_button.pack(side="right", padx=3)
    self.select_all_button.pack(side="right")
    self.remove_selected_button = SoftButton(
        selection,
        text="移除选中",
        command=self.remove_selected,
        width=98,
        height=33,
        icon="remove",
        variant="ghost",
    )
    self.clear_button = SoftButton(
        selection,
        text="清空列表",
        command=self.clear_queue,
        width=98,
        height=33,
        variant="ghost",
        icon="clear",
    )
    self.remove_selected_button.grid(row=0, column=0, sticky="ew", padx=(0, 4))
    self.clear_button.grid(row=0, column=1, sticky="ew", padx=(4, 0))
    self.controls.extend(
        [
            self.select_all_button,
            self.select_none_button,
            self.remove_selected_button,
            self.clear_button,
        ]
    )
    self.summary.trace_add("write", lambda *_: list_name.set("待转换  " + str(len(self.jobs))))

    detail = tk.Frame(main, bg="#FFFFFF")
    detail.grid(row=0, column=1, sticky="nsew")
    detail.columnconfigure(0, weight=1)
    detail.rowconfigure(1, weight=1)
    self.editor = tk.Toplevel(root)
    self.editor.withdraw()
    self.editor.transient(root)
    self.editor.configure(bg="#FFFFFF")
    self.editor.columnconfigure(0, weight=1)
    self.editor.rowconfigure(0, weight=1)
    self.editor.protocol("WM_DELETE_WINDOW", lambda: desktop.close_editor(self))
    self.editor.bind("<Escape>", lambda event: desktop.close_editor(self))
    self.metadata_surface = top = tk.Frame(self.editor, bg="#FFFFFF")
    top.grid(row=0, column=0, sticky="nsew")
    top.columnconfigure(1, weight=1)
    top.rowconfigure(0, weight=1)
    actions = tk.Frame(top, bg=BG, padx=round(20 * scale), pady=round(12 * scale))
    actions.grid(row=2, column=0, columnspan=2, sticky="ew")
    tk.Frame(top, bg=LINE, height=1).grid(row=1, column=0, columnspan=2, sticky="ew")
    self.cover_panel = tk.Toplevel(root)
    self.cover_panel.withdraw()
    self.cover_panel.title("当前封面")
    self.cover_panel.transient(root)
    self.cover_panel.configure(bg="#FFFFFF", padx=int(18 * scale), pady=int(18 * scale))
    self.cover_panel.columnconfigure(1, weight=1)

    def hide_cover(event=None):
        self.cover_panel.grab_release()
        self.cover_panel.withdraw()

    self.cover_panel.protocol("WM_DELETE_WINDOW", hide_cover)
    self.cover_panel.bind("<Escape>", hide_cover)
    coverbox = tk.Frame(self.cover_panel, bg="#FFFFFF")
    coverbox.grid(row=0, column=0, sticky="n", padx=(0, int(20 * scale)))
    self.cover_label = tk.Label(coverbox, bg="#FFFFFF", bd=0)
    self.cover_label.pack()
    self.shared_button = SoftButton(
        coverbox, text="采用此图", height=28, command=lambda: desktop.use_suggested(self)
    )
    info = tk.Frame(top, bg="#FFFFFF")
    info.grid(row=0, column=1, sticky="nsew", padx=round(20 * scale), pady=round(18 * scale))
    info.columnconfigure(0, weight=1)
    self.title = tk.StringVar()
    self.author = tk.StringVar()
    self.encoding = tk.StringVar(value="自动")
    self.rule = tk.StringVar(value="自动（中文 / 英文）")
    self.regex = tk.StringVar()
    fields = tk.Frame(info, bg="#FFFFFF")
    fields.grid(row=0, column=0, sticky="ew")
    for index, (name, variable, face) in enumerate(
        (
            ("书名", self.title, (FONT, 12)),
            ("作者", self.author, ("Microsoft YaHei UI", 12)),
        )
    ):
        fields.columnconfigure(index, weight=3 if index == 0 else 2)
        field = tk.Frame(fields, bg="#FFFFFF")
        field.grid(row=0, column=index, sticky="ew", padx=(0, int(8 * scale)) if index == 0 else 0)
        tk.Label(field, text=name, bg="#FFFFFF", fg=MUTED, font=("Microsoft YaHei UI", 9)).pack(
            anchor="w"
        )
        entry = ttk.Entry(field, textvariable=variable, font=face, width=1)
        if not index:
            self.title_entry = entry
        entry.bind("<Return>", lambda event: desktop.close_editor(self, save=True))
        entry.pack(fill="x", pady=(int(4 * scale), int(6 * scale)))
        self.controls.append(entry)
    source_row = tk.Frame(info, bg="#FFFFFF")
    source_row.grid(row=1, column=0, sticky="ew", pady=(round(5 * scale), 0))
    source_row.columnconfigure(1, weight=1)
    tk.Label(
        source_row, text="源文件", bg="#FFFFFF", fg=MUTED, font=("Microsoft YaHei UI", 9)
    ).grid(row=0, column=0, sticky="w", padx=(0, int(8 * scale)))
    self.source_name = tk.StringVar(value="尚未导入文件")
    self.source_path = ""
    self.source_label = tk.Label(
        source_row,
        textvariable=self.source_name,
        bg="#FFFFFF",
        fg="#607086",
        font=("Microsoft YaHei UI", 9),
        width=1,
        anchor="w",
    )
    self.source_label.grid(row=0, column=1, sticky="ew")
    self.source_tip = Tooltip(self.source_label, lambda: self.source_path or "原文件名与位置")
    desktop.elide(self.source_label, self.source_name)
    self.save_metadata_button = SoftButton(
        actions,
        text="保存",
        command=lambda: desktop.close_editor(self, save=True),
        height=33,
        primary=True,
    )
    self.save_metadata_button.pack(side="right")
    SoftButton(actions, text="取消", command=lambda: desktop.close_editor(self), height=33).pack(
        side="right", padx=round(8 * scale)
    )
    self.controls.append(self.save_metadata_button)
    cover_data = tk.Frame(self.cover_panel, bg="#FFFFFF")
    cover_data.grid(row=0, column=1, sticky="ew")
    cover_data.columnconfigure(0, weight=1)
    action = tk.Frame(cover_data, bg="#FFFFFF")
    action.grid(row=2, column=0, sticky="ew")
    self.search_cover_button = SoftButton(
        action,
        text="选择其他封面",
        command=lambda: (hide_cover(), search(self, choose=True)),
        height=32,
    )
    self.import_cover_button = SoftButton(
        action, text="本地封面", command=self.import_cover, height=32
    )
    self.paste_cover_button = SoftButton(
        action, text="粘贴封面", command=self.paste_cover, height=32
    )
    self.text_cover_button = SoftButton(
        action, text="生成封面", command=self.clear_cover, height=32
    )
    for control in (
        self.search_cover_button,
        self.import_cover_button,
        self.paste_cover_button,
        self.text_cover_button,
    ):
        control.pack(side="left", padx=(0, int(5 * scale)))
        self.controls.append(control)
    self.paste_cover_tip = Tooltip(self.paste_cover_button, "从剪贴板粘贴图片")
    self.notes = tk.StringVar(value="导入作品后，自动识别书名、作者与章节。")
    self.notes_label = tk.Label(
        cover_data,
        textvariable=self.notes,
        bg="#FFFFFF",
        fg=MUTED,
        font=("Microsoft YaHei UI", 9),
        anchor="w",
        justify="left",
        height=1,
        wraplength=int(460 * scale),
    )
    self.notes_label.grid(row=3, column=0, sticky="ew", pady=(int(9 * scale), 0))
    self.notes_tip = Tooltip(self.notes_label, self.notes.get)
    self.cover_info = tk.StringVar(value="")
    self.cover_info_label = tk.Label(
        cover_data,
        textvariable=self.cover_info,
        bg="#FFFFFF",
        fg="#5D687A",
        font=("Microsoft YaHei UI", 9),
        anchor="w",
        justify="left",
        height=1,
        wraplength=int(460 * scale),
    )
    self.cover_info_label.grid(row=4, column=0, sticky="ew", pady=(int(3 * scale), 0))
    self.cover_detail_tip = Tooltip(self.cover_info_label, self.cover_info.get)
    cover_data.bind(
        "<Configure>",
        lambda event: (
            self.notes_label.configure(wraplength=max(80, event.width)),
            self.cover_info_label.configure(wraplength=max(80, event.width)),
        ),
    )

    self.preview_surface = workspace = tk.Frame(detail, bg="#FFFFFF")
    self.preview_surface.grid(row=1, column=0, sticky="nsew")
    workspace.columnconfigure(0, weight=1)
    workspace.rowconfigure(2, weight=1)
    modebar = self.metadata_bar = tk.Frame(workspace, bg="#FFFFFF")
    modebar.grid(row=0, column=0, sticky="ew", pady=round(13 * scale), padx=round(17 * scale))
    self.metadata_rule = tk.Frame(workspace, height=1, bg=LINE)
    self.metadata_rule.grid(row=1, column=0, sticky="ew")
    pages = tk.Frame(workspace, bg="#FFFFFF")
    pages.grid(row=2, column=0, sticky="nsew")
    pages.columnconfigure(0, weight=1)
    pages.rowconfigure(0, weight=1)
    preview = tk.Frame(pages, bg="#FFFFFF")
    logs = tk.Frame(pages, bg="#FFFFFF", padx=round(18 * scale), pady=round(16 * scale))
    quality = tk.Frame(pages, bg="#FFFFFF", padx=round(18 * scale), pady=round(16 * scale))
    for page in (preview, logs, quality):
        page.grid(row=0, column=0, sticky="nsew")
    self.workspace_tabs = SegmentedControl(
        header,
        ("整理", "转换记录", "检查  99"),
        lambda index: (preview, logs, quality)[index].tkraise(),
        scale,
    )
    self.workspace_tabs.configure(bg=BG)
    self.workspace_tabs.pack(side="left")
    desktop.metadata_actions(self, modebar)
    desktop.modebar(self, modebar, quality)
    preview.tkraise()
    self.preview_title = tk.StringVar(value="请选择章节")
    self.preview_split = QuietPanedWindow(preview, scale=scale)
    self.preview_split.pack(fill="both", expand=True)
    cf = tk.Frame(self.preview_split, bg="#FFFFFF")
    bf = tk.Frame(self.preview_split, bg="#FFFFFF")
    self.preview_split.add(cf, minsize=int(208 * scale), stretch="always")
    self.preview_split.add(bf, minsize=int(306 * scale), stretch="always")
    self.catalog_pane = cf
    self.body_pane = bf
    # The native paned window can clamp the sash again after an idle resize.
    bf.bind("<Configure>", lambda e: self.preview_split.place_divider(), add="+")
    ratio = self.settings.get("preview_ratio", 0.29)
    self.preview_ratio = (
        ratio if isinstance(ratio, (float, int)) and 0.15 <= ratio <= 0.82 else 0.29
    )
    self.preview_resize_job = None
    self.preview_split.bind("<Configure>", self.schedule_preview_resize, add="+")
    self.preview_split.bind("<ButtonRelease-1>", self.remember_preview_ratio, add="+")
    self.preview_split.bind("<<SashMoved>>", self.remember_preview_ratio)
    cf.columnconfigure(0, weight=1)
    cf.rowconfigure(0, weight=1)
    bf.columnconfigure(0, weight=1)
    bf.rowconfigure(2, weight=1)
    self.chapter_tree = PixelTreeview(
        cf, columns=("line",), show="tree headings", selectmode="browse", height=1
    )
    self.chapter_tree.heading("#0", text="章节与分卷")
    self.chapter_tree.heading("line", text="行号")
    self.chapter_tree.column("#0", width=int(390 * scale), minwidth=80, stretch=True)
    self.chapter_tree.column(
        "line", width=int(50 * scale), minwidth=30, stretch=False, anchor="center"
    )
    self.chapter_tree.tag_configure(
        "full", foreground="#285EAA", font=("Microsoft YaHei UI", 10, "bold")
    )
    self.chapter_tree.tag_configure(
        "volume", foreground="#465A74", font=("Microsoft YaHei UI", 10, "bold")
    )
    self.chapter_tree.bind("<Button-3>", self.outline_menu)
    self.chapter_scroll = SlimScrollbar(cf, command=self.chapter_tree.yview)
    self.chapter_tree.configure(yscrollcommand=self.chapter_scroll.set)
    self.chapter_tree.grid(row=0, column=0, sticky="nsew")
    self.chapter_scroll.grid(row=0, column=1, sticky="ns")
    self.chapter_tree.bind("<<TreeviewSelect>>", self.show_chapter)
    toolbar = tk.Frame(bf, bg="#FFFFFF")
    toolbar.grid(
        row=0, column=0, columnspan=2, sticky="ew", padx=round(18 * scale), pady=round(7 * scale)
    )
    toolbar.columnconfigure(0, weight=1)
    self.body_caption = tk.Label(
        toolbar,
        text="正文预览",
        bg="#FFFFFF",
        fg=MUTED,
        font=(FONT, 10, "bold"),
        anchor="w",
        width=1,
        padx=round(10 * scale),
    )
    self.body_caption.grid(row=0, column=0, sticky="ew")
    chapter_actions = tk.Frame(toolbar, bg="#FFFFFF")
    chapter_actions.grid(row=0, column=1, sticky="e")
    self.outline_buttons = [
        self.button(chapter_actions, "章节改名", self.rename_chapter, variant="ghost", icon="edit"),
        self.button(
            chapter_actions, "重新识别", self.reset_chapters, variant="ghost", icon="reload"
        ),
    ]
    desktop.comic_controls(self, toolbar, chapter_actions)
    self.preview_header = tk.Label(
        bf,
        textvariable=self.preview_title,
        bg="#FFFFFF",
        fg=INK,
        font=("SimSun", 16, "bold"),
        anchor="w",
        padx=round(30 * scale),
        pady=round(9 * scale),
        width=1,
    )
    self.preview_header.grid(row=1, column=0, columnspan=2, sticky="ew")
    desktop.elide(self.preview_header, self.preview_title, round(66 * scale))
    self.chapter_tip = Tooltip(self.preview_header, self.preview_title.get)
    self.body = tk.Text(
        bf,
        width=1,
        height=1,
        wrap="char",
        bg="#FFFFFF",
        fg=INK,
        font=("SimSun", 13),
        spacing2=round(11 * scale),
        relief="flat",
        bd=0,
        highlightthickness=0,
        padx=round(32 * scale),
        pady=round(8 * scale),
        spacing3=round(13 * scale),
        state="disabled",
    )
    self.body.tag_configure("paragraph", lmargin1=round(34 * scale))
    self.body.bind("<Configure>", lambda event: desktop.resize_page(self))
    self.body_scroll = SlimScrollbar(bf, command=self.body.yview)
    self.body.configure(yscrollcommand=self.body_scroll.set)
    self.body.grid(row=2, column=0, sticky="nsew")
    self.body_scroll.grid(row=2, column=1, sticky="ns")
    log_tools = tk.Frame(logs, bg="#FFFFFF")
    log_tools.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, int(8 * scale)))
    tk.Label(
        log_tools, text="本次转换进度", bg="#FFFFFF", fg=MUTED, font=("Microsoft YaHei UI", 9)
    ).pack(side="left")
    self.button(
        log_tools, "复制脱敏摘要", self.copy_diagnostics, pack={"side": "right"}, managed=False
    )
    self.button(log_tools, "打开日志", self.open_report, pack={"side": "right"}, managed=False)
    import drafts

    self.retry_button = self.button(
        log_tools, "重试未完成", lambda: drafts.retry(self), pack={"side": "left", "padx": 10}
    )
    actions = tk.Frame(quality, bg="#FFFFFF")
    actions.pack(side="bottom", fill="x", before=self.quality_text, pady=(9, 0))
    self.organize_all_button = self.button(actions, "全部重新识别", self.organize_all)
    self.prepare_all_button = self.button(actions, "补齐全部封面 · 50 本", self.prepare_all)
    logs.columnconfigure(0, weight=1)
    logs.rowconfigure(1, weight=1)
    self.logs = tk.Text(
        logs,
        width=1,
        height=1,
        wrap="word",
        bg="#FFFFFF",
        fg="#647286",
        font=("Microsoft YaHei UI", 10),
        relief="flat",
        bd=0,
        highlightthickness=0,
        state="disabled",
    )
    self.log_scroll = SlimScrollbar(logs, command=self.logs.yview)
    self.logs.configure(yscrollcommand=self.log_scroll.set)
    self.logs.grid(row=1, column=0, sticky="nsew")
    self.log_scroll.grid(row=1, column=1, sticky="ns")
    from studio import step

    nav = tk.Frame(bf, bg="#FFFFFF")
    nav.grid(
        row=3, column=0, columnspan=2, sticky="ew", padx=round(25 * scale), pady=round(12 * scale)
    )
    self.position = tk.StringVar()
    for side, name, delta, icon_name in (
        ("left", "上一章或上一页", -1, "left"),
        ("right", "下一章或下一页", 1, "right"),
    ):
        button = SoftButton(
            nav,
            name,
            lambda d=delta: step(self, d),
            width=36,
            height=28,
            variant="subtle",
            icon=icon_name,
            icon_only=True,
        )
        button.pack(side=side)
        Tooltip(button, name)
    tk.Label(nav, textvariable=self.position, bg="#FFFFFF", fg=MUTED, font=("Segoe UI", 10)).pack(
        pady=round(2 * scale)
    )
    self.welcome = tk.Frame(preview, bg="#FFFFFF")
    center = tk.Frame(self.welcome, bg="#FFFFFF")
    center.place(relx=0.5, rely=0.475, anchor="center")
    self.welcome_mark = ImageTk.PhotoImage(brand_mark(int(56 * scale)), master=root)
    tk.Label(center, image=self.welcome_mark, bg="#FFFFFF").pack(pady=12)
    tk.Label(
        center, text="导入书籍或漫画", font=("Microsoft YaHei UI", 16, "bold"), fg=INK, bg="#FFFFFF"
    ).pack()
    tk.Label(
        center,
        text="拖入文件或文件夹，或从下方选择",
        font=("Microsoft YaHei UI", 10),
        fg=MUTED,
        bg="#FFFFFF",
    ).pack(pady=(8, 20))
    row = tk.Frame(center, bg="#FFFFFF")
    row.pack()
    from studio import comic_menu, search

    self.button(row, "导入书籍", self.add_files, primary=True, icon="document")
    welcome_comic = self.button(
        row, "导入漫画", lambda: comic_menu(self, welcome_comic), icon="picture"
    )
    self.placeholder_cover()
    root.bind("<Control-o>", lambda event: self.add_files())
    root.bind("<Control-Return>", lambda event: self.start())
    root.bind("<F5>", lambda event: self.apply_current())
    self.file_drop = NativeFileDrop(
        root,
        [self.sidebar_surface, sidebar, self.tree, self.empty_queue],
        self.add_paths,
        on_limit=self.reject_import,
    )
