# SPDX-License-Identifier: AGPL-3.0-only
"""Desktop toolbar, book editor and single-page comic preview."""

import tkinter as tk
from tkinter import filedialog, font, ttk, messagebox
from pathlib import Path
from PIL import ImageTk
from layout_widgets import Tooltip
from comics import DEVICES, DIRECTIONS, preview_job, ARCHIVE_MASK
from paths import APP_ROOT
from branding import VERSION_LABEL
import drafts
from folder_picker import choose_folders

from appearance import PAPER as WHITE, INK, MUTED, BLUE, FONT


def import_comic(ui, folder, merge=False):
    if ui.busy:
        return
    if folder:
        title = "选择要合订的文件夹（可多选）" if merge else "选择漫画文件夹（可多选）"
        try:
            paths = choose_folders(ui.root, title)
        except OSError:
            messagebox.showerror(
                "无法选择文件夹", "请重新打开选择窗口，或将漫画文件夹拖入书单。", parent=ui.root
            )
            return
        if paths:
            ui.add_paths(paths, comics_only=True, merge_folders=merge)
    else:
        paths = filedialog.askopenfilenames(
            parent=ui.root, title="选择漫画压缩包", filetypes=[("漫画压缩包", ARCHIVE_MASK)]
        )
        if paths:
            ui.add_paths(paths, comics_only=True)


def popup(parent, actions):
    if hasattr(parent, "menu"):
        parent.menu.destroy()
    menu = parent.menu = tk.Menu(parent, tearoff=False, font=("Microsoft YaHei UI", 10))
    try:
        for title, callback in actions:
            if not title:
                menu.add_separator()
            else:
                menu.add_command(label=title, command=callback)
        menu.tk_popup(parent.winfo_rootx(), parent.winfo_rooty() + parent.winfo_height())
    finally:
        menu.grab_release()


def settings(ui, section):
    window = ui.show_settings()
    if window:
        window.select_section(section)


def toolbar(ui, bar):
    import studio

    tk.Label(bar, text="ZBook", fg=INK, bg=bar["bg"], font=("Segoe UI", 14, "bold")).pack(
        side="left"
    )
    tk.Label(
        bar, text=VERSION_LABEL, fg="#667488", bg=bar["bg"], font=("Microsoft YaHei UI", 9)
    ).pack(side="left", padx=(7, 18))
    ui.settings_button = ui.button(
        bar, "设置", ui.show_settings, pack={"side": "right"}, icon="settings", variant="ghost"
    )
    ui.comic_button = ui.button(
        bar,
        "导入漫画",
        lambda: studio.comic_menu(ui),
        pack={"side": "right", "padx": round(ui.ui_scale * 9)},
        icon="picture",
        variant="ghost",
        chevron=True,
    )
    ui.import_folder_button = ui.button(
        bar,
        "导入书籍选项",
        lambda: studio.book_menu(ui),
        pack={"side": "right"},
        icon="down",
        icon_only=True,
        width=29,
        variant="last",
    )
    ui.import_files_button = ui.button(
        bar, "导入书籍", ui.add_files, pack={"side": "right"}, icon="document", variant="first"
    )
    ui.book_tip = Tooltip(ui.import_folder_button, "导入文件夹或设置文件名格式")
    ui.import_files_button.bind("<Alt-Down>", lambda e: studio.book_menu(ui))
    ui.root.bind("<F2>", lambda event: edit_book(ui))
    ui.root.bind("<Control-Shift-O>", lambda event: drafts.load(ui))


def metadata_actions(ui, bar):
    import studio

    ui.cover_menu_button = ui.button(
        bar,
        "封面选项",
        lambda: studio.cover_menu(ui),
        pack={"side": "right"},
        variant="last",
        icon="down",
        width=29,
        icon_only=True,
    )
    ui.quick_cover_button = ui.button(
        bar,
        "搜索全部小说封面",
        lambda: studio.search(ui),
        icon="cover",
        pack={"side": "right"},
        variant="first",
    )
    ui.edit_button = ui.button(
        bar,
        "编辑信息",
        lambda: edit_book(ui),
        icon="edit",
        pack={"side": "right", "padx": round(8 * ui.ui_scale)},
        variant="ghost",
    )
    ui.device_button = ui.button(
        bar,
        "设备",
        lambda: settings(ui, "设备与漫画"),
        pack={"side": "right"},
        variant="ghost",
        icon="device",
        width=66,
    )
    ui.device_button.pack_forget()
    ui.more_covers_tip = Tooltip(ui.cover_menu_button, "选择、替换或设置封面")
    ui.cover_menu_button.bind("<Alt-Down>", lambda e: studio.cover_menu(ui))


def shorten(path, measure, width):
    if measure(path) <= width:
        return path
    lo, hi = 0, len(path)

    def fit(n):
        left = min(n, max(min(3, n), n // 3))
        right = n - left
        return path[:left] + "…" + (path[-right:] if right else "")

    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(fit(mid)) <= width:
            lo = mid
        else:
            hi = mid - 1
    return fit(lo)


def destination(ui, bar):
    from studio import popup

    def reset():
        ui.output.set(str(APP_ROOT))
        ui.persist()

    def menu(event=None):
        if ui.busy or ui.root.grab_current():
            return "break"
        ui.path_tooltip.hide()
        popup(
            ui.open_folder_button,
            [
                ("打开所在文件夹", ui.open_output, "folder"),
                ("更改保存位置…", ui.choose_output, "edit"),
                ("", None),
                ("恢复程序目录", reset, "reload"),
            ],
        )
        return "break"

    ui.open_folder_button = ui.button(
        bar,
        "保存位置选项",
        menu,
        icon="folder",
        variant="link",
        icon_only=True,
        width=28,
    )
    ui.output_tip = Tooltip(ui.open_folder_button, "保存位置选项")
    caption_label = tk.Label(
        bar, text="保存到", cursor="hand2", fg=MUTED, bg=bar["bg"], font=(FONT, 10)
    )
    caption_label.pack(side="left")
    caption_label.bind("<ButtonRelease-1>", menu)
    host = tk.Frame(bar, height=round(33 * ui.ui_scale), bg=bar["bg"])
    host.pack(side="left", fill="x", expand=True)
    ui.path_label = label = tk.Label(
        host,
        width=1,
        bg=bar["bg"],
        fg=INK,
        anchor="w",
        cursor="hand2",
        font=(FONT, 10),
        padx=4,
        pady=5,
        takefocus=True,
    )
    face = font.Font(label, font=label.cget("font"))

    def refresh(*args):
        available = max(0, host.winfo_width() - button.winfo_reqwidth() - 12)
        caption = shorten(ui.output.get(), face.measure, available)
        used = min(available, face.measure(caption)) + 10
        label.configure(text=caption)
        label.place(x=0, y=0, width=used, relheight=1)
        button.place(x=used, y=0)

    host.bind("<Configure>", refresh)
    for event in ("<ButtonRelease-1>", "<Return>", "<space>", "<Alt-Down>"):
        label.bind(event, menu)
    label.bind("<FocusIn>", lambda e: label.configure(fg=BLUE))
    label.bind("<FocusOut>", lambda e: label.configure(fg=INK))
    ui.output.trace_add("write", refresh)
    ui.path_tooltip = Tooltip(label, ui.output.get)

    button = ui.button(
        host,
        "保存位置选项",
        menu,
        variant="link",
        icon_only=True,
        width=26,
        icon="down",
        pack={"side": "right"},
    )
    ui.path_arrow = button
    Tooltip(button, "保存位置选项")
    button.pack_forget()


def edit_book(ui):
    job = ui.current_job()
    if not job or ui.busy:
        return
    from settings_dialog import centered_geometry

    win = ui.editor
    win.title("编辑书籍信息")
    win.update_idletasks()
    w, h, x, y = centered_geometry(
        ui.root, int(680 * ui.ui_scale), max(win.winfo_reqheight() + 10, int(185 * ui.ui_scale))
    )
    win.geometry(f"{w}x{h}{x:+d}{y:+d}")
    from studio import reveal

    reveal(win)
    win.grab_set()
    ui.title_entry.focus_set()
    ui.title_entry.selection_range(0, "end")


def show_cover(ui):
    from settings_dialog import centered_geometry

    job = ui.current_job()
    if not job or ui.busy:
        return
    win = ui.cover_panel
    ui.preview_cover()
    ui.shared_button.pack_forget()
    ui.suggested = None
    if not job.cover_path and any("共用" in n for n in job.notes):
        for f in ("cover.jpg", "cover.png"):
            path = Path(job.path).with_name(f)
            if not path.is_file():
                continue
            try:
                from safe_image import open_image

                with open_image(path) as image:
                    image.thumbnail(ui.cover_preview_size)
                    ui.shared_photo = ImageTk.PhotoImage(image, master=ui.root)
                ui.cover_label.configure(image=ui.shared_photo)
                ui.suggested = str(path)
                ui.cover_info.set(f"左图为共用的 {f}，点击「采用此图」才会用于本书")
                ui.shared_button.pack(pady=(4, 0))
                break
            except OSError, ValueError:
                continue
    win.update_idletasks()
    w, h, x, y = centered_geometry(
        ui.root, int(770 * ui.ui_scale), max(win.winfo_reqheight() + 10, int(255 * ui.ui_scale))
    )
    win.geometry(f"{w}x{h}{x:+d}{y:+d}")
    win.deiconify()
    win.lift()
    win.grab_set()
    win.focus_set()


def use_suggested(ui):
    if not ui.suggested:
        return
    from safe_image import open_image

    try:
        with open_image(ui.suggested) as image:
            ui.assign_local_image(image, "手动采用同目录共用封面")
        ui.shared_button.pack_forget()
    except (OSError, ValueError) as exc:
        messagebox.showerror("无法读取图片", str(exc), parent=ui.cover_panel)


def close_editor(ui, save=False):
    job = ui.current_job()
    if not job:
        return
    if save and not ui.save_fields():
        messagebox.showwarning("书名为空", "请填写书名", parent=ui.editor)
        return
    if not save:
        ui.title.set(job.title)
        ui.author.set(job.author)
    ui.editor.grab_release()
    ui.editor.withdraw()
    ui.edit_button.focus_set()
    if save:
        ui.status.set("已保存书籍信息")
    ui.refresh_job(job)
    ui.preview_cover()
    ui.persist()


def elide(label, source, padding=8):
    face = font.Font(label, font=label.cget("font"))
    shown = tk.StringVar(label)
    label.configure(textvariable=shown)

    def refresh(*_):
        width = max(0, label.winfo_width() - padding)
        value = source.get()
        if face.measure(value) > width:
            lo, hi = 0, len(value)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if face.measure(value[:mid] + "…") <= width:
                    lo = mid
                else:
                    hi = mid - 1
            value = value[:lo] + "…"
        shown.set(value)

    label.bind("<Configure>", refresh, add="+")
    source.trace_add("write", refresh)


def status_feedback(ui):
    from appearance import Transition, blend

    label = ui.status_label
    effect = Transition(label)

    def refresh(*_):
        effect.cancel()
        if ui.status.get().startswith(("已保存", "已应用", "已设第", "已补入", "已移除")):
            effect.run(900, lambda t: label.configure(fg=blend("#137354", MUTED, t)))
        else:
            label.configure(fg=MUTED)

    ui.status.trace_add("write", refresh)


def modebar(ui, parent, quality):
    parent = tk.Frame(parent, bg=WHITE)
    parent.pack(side="left", fill="x", expand=True)
    ui.summary_title = tk.StringVar()
    ui.title_caption = tk.Label(
        parent,
        textvariable=ui.summary_title,
        bg=WHITE,
        fg=INK,
        font=("Microsoft YaHei UI", 14, "bold"),
        anchor="w",
        width=1,
    )
    ui.title_caption.pack(fill="x")
    elide(ui.title_caption, ui.summary_title)
    ui.preview_info = tk.StringVar()
    ui.book_summary = tk.StringVar()
    ui.preview_caption = tk.Label(
        parent,
        textvariable=ui.preview_info,
        bg=WHITE,
        fg=MUTED,
        font=(FONT, 9),
        width=1,
        anchor="w",
    )
    ui.preview_caption.pack(fill="x")
    elide(ui.preview_caption, ui.book_summary)
    ui.info_tip = Tooltip(ui.preview_caption, ui.book_summary.get)
    ui.title_tip = Tooltip(ui.title_caption, ui.summary_title.get)
    ui.quality_label = tk.StringVar(value="质量报告")

    def change(*_):
        ui.workspace_tabs.labels = (
            "整理",
            "转换记录",
            ui.quality_label.get().replace("质量报告", "检查"),
        )
        ui.workspace_tabs.draw()

    ui.quality_label.trace_add("write", change)
    ui.quality_text = text = tk.Text(
        quality,
        bg=WHITE,
        fg=INK,
        width=1,
        height=1,
        relief="flat",
        wrap="char",
        padx=10,
        pady=8,
        font=("Microsoft YaHei UI", 10),
        spacing3=5,
        state="disabled",
    )
    from ui_widgets import SlimScrollbar

    scroll = SlimScrollbar(quality, command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    text.tag_configure("heading", font=("Microsoft YaHei UI", 12, "bold"))
    import review

    ui.review_links = {}
    text.bind("<Button-1>", lambda event: review.locate(ui, event))
    text.tag_bind("name", "<Enter>", lambda e: text.configure(cursor="hand2"))
    text.tag_bind("name", "<Leave>", lambda e: text.configure(cursor="arrow"))
    text.tag_configure("name", foreground="#185EAD", font=("Microsoft YaHei UI", 10, "bold"))
    text.tag_bind("action", "<Enter>", lambda e: text.configure(cursor="hand2"))
    text.tag_bind("action", "<Leave>", lambda e: text.configure(cursor="arrow"))
    text.tag_configure("warning", foreground="#95510C")
    text.tag_configure("ok", foreground="#18735B")


def comic_controls(ui, bar, novel):
    ui.novel_actions = novel
    ui.page_actions = group = tk.Frame(bar, bg=WHITE)
    ui.direction = tk.StringVar()
    ui.direction_box = ttk.Combobox(
        group,
        textvariable=ui.direction,
        state="readonly",
        values=tuple(DIRECTIONS.values()),
        width=8,
    )
    ui.direction_box.pack(side="left", padx=(0, 8))

    def change(event):
        job = ui.current_job()
        if job and job.kind == "comic" and not ui.busy:
            job.direction = next(k for k, v in DIRECTIONS.items() if v == ui.direction.get())
            ui.refresh_job(job)

    ui.direction_box.bind("<<ComboboxSelected>>", change)
    from studio import sort_sections

    ui.sort_button = ui.button(
        group, "分篇排序", lambda: sort_sections(ui), variant="ghost", icon="sort"
    )
    ui.page_button = ui.button(group, "设此页为封面", lambda: select_cover(ui), variant="link")
    ui.comic_refresh_button = ui.button(
        group, "重新识别", ui.reset_chapters, variant="ghost", icon="reload", pack={"side": "left"}
    )


def update_controls(ui):
    job = ui.current_job()
    comic = bool(job and job.kind == "comic")
    label = "搜索全部漫画封面" if comic else "搜索全部小说封面"
    if ui.quick_cover_button.label != label:
        ui.quick_cover_button.configure(text=label)
    ui.edit_button.state(["disabled"] if not job or ui.busy else ["!disabled"])
    for button in (ui.quick_cover_button, ui.cover_menu_button):
        button.state(["disabled"] if ui.busy or not job else ["!disabled"])
    for button in (
        ui.search_cover_button,
        ui.import_cover_button,
        ui.paste_cover_button,
        ui.text_cover_button,
    ):
        button.state(["disabled"] if ui.busy else ["!disabled"])
    if comic:
        ui.text_cover_button.pack_forget()
    elif not ui.text_cover_button.winfo_manager():
        ui.text_cover_button.pack(side="left")
    ui.summary_title.set(job.title if job else "")
    ui.page_button.state(["disabled"] if ui.busy or not comic or not ui.parsed else ["!disabled"])
    ui.direction_box.configure(state="disabled" if ui.busy else "readonly")
    ui.comic_refresh_button.state(
        ["disabled"] if ui.busy or not comic or job.id in ui.preparing else ["!disabled"]
    )
    if comic and not ui.device_button.winfo_manager():
        ui.device_button.pack(side="right", after=ui.edit_button)
    elif not comic and ui.device_button.winfo_manager():
        ui.device_button.pack_forget()
    if comic:
        ui.novel_actions.grid_remove()
        ui.page_actions.grid(row=0, column=1, sticky="e")
        ui.direction.set(DIRECTIONS[job.direction])
        ui.preview_info.set(
            f"{job.chapter_count or '…'} 页   ·   "
            + ui.queue_cover_label(job)
            + "   ·   "
            + DEVICES[job.device][0].split(" · ")[0]
        )
    else:
        ui.page_actions.grid_remove()
        ui.novel_actions.grid()
    minimum = round((480 if comic else 306) * ui.ui_scale)
    if int(ui.preview_split.panecget(ui.body_pane, "minsize")) != minimum:
        ui.preview_split.paneconfigure(ui.body_pane, minsize=minimum)
        ui.schedule_preview_resize()
    ui.chapter_tree.heading("#0", text="分篇目录" if comic else "章节目录")
    ebook = job and Path(job.path).suffix.lower() in (".epub", ".mobi")
    ui.chapter_tree.heading("line", text="页码" if comic else "序号" if ebook else "行号")
    ui.body_caption.configure(text="页面预览" if comic else "正文预览")
    ui.preview_header.configure(
        font=(FONT, 11, "bold") if comic else ("SimSun", 16, "bold"),
        pady=round((2 if comic else 9) * ui.ui_scale),
    )
    ui.body.configure(
        padx=round((8 if comic else 32) * ui.ui_scale),
        spacing3=0 if comic else round(13 * ui.ui_scale),
    )


def select_cover(ui):
    job = ui.current_job()
    selected = ui.chapter_tree.selection()
    if (
        ui.busy
        or not job
        or job.kind != "comic"
        or not selected
        or not ui.parsed
        or ui.parsed.encoding != "漫画"
        or selected[0] not in ui.outline_nodes
    ):
        return
    job.cover_page = ui.outline_nodes[selected[0]]["start"] + 1
    job.cover_path = ""
    job.cover_mode = "page"
    job.pinned_page = ui.parsed.chapters[job.cover_page - 1].text
    job.cover_source = f"漫画第 {job.cover_page} 页"
    ui.cover_results.pop(job.id, None)
    ui.comic_thumbs.pop(job.id, None)
    ui.preview_cover()
    ui.refresh_job(job)
    ui.status.set(f"已设第 {job.cover_page} 页为封面，正文仍从第 1 页开始")
    show_page(ui, job, job.cover_page - 1)


def show_page(ui, job, index):
    if not ui.parsed or ui.parsed.encoding != "漫画" or index >= len(ui.parsed.chapters):
        return
    ui.preview_lines[job.id] = index + 1
    if hasattr(ui, "position"):
        ui.position.set(f"{index+1}  /  {len(ui.parsed.chapters)}")
    ui.preview_title.set(
        f"第 {index+1} 页 / {len(ui.parsed.chapters)}"
        + ("    ·    封面" if not job.cover_path and index + 1 == job.cover_page else "")
    )
    token = ui.page_token = object()
    if ui.page_future:
        ui.page_future.cancel()
    size = (
        max(90, ui.body.winfo_width() - int(25 * ui.ui_scale)),
        max(100, ui.body.winfo_height() - int(26 * ui.ui_scale)),
    )
    member = ui.parsed.chapters[index].text
    ui.set_text(ui.body, "正在读取页面…")

    def work():
        try:
            result = preview_job(job, member, size)
        except Exception as exc:
            result = str(exc)
        ui.events.put(("comic_preview", token, job.id, result))

    ui.page_future = ui.analysis_pool.submit(work)


def resize_page(ui):
    if ui.page_resize_timer:
        ui.root.after_cancel(ui.page_resize_timer)

    def redraw():
        ui.page_resize_timer = None
        job = ui.current_job()
        if not ui.closing and job and job.kind == "comic" and ui.parsed:
            ui.show_chapter()

    ui.page_resize_timer = ui.root.after(170, redraw)


def receive_page(ui, event):
    _, token, book, image = event
    if token is not ui.page_token or book != ui.current or ui.closing:
        return
    if isinstance(image, str):
        ui.set_text(ui.body, "页面无法预览 · " + image)
        return
    job = ui.current_job()
    if (
        job
        and ui.preview_lines.get(job.id) == job.cover_page
        and ui.comic_thumbs.get(job.id, (None,))[0] != job.cover_page
    ):
        install_cover(ui, job, image)
    ui.page_photo = ImageTk.PhotoImage(image, master=ui.root)
    body = ui.body
    body.configure(state="normal")
    body.delete("1.0", "end")
    body.image_create("1.0", image=ui.page_photo)
    body.tag_configure("page", justify="center")
    body.tag_add("page", "1.0", "end-1c")
    body.configure(state="disabled")


def install_cover(ui, job, image):
    thumb = image.copy()
    thumb.thumbnail(ui.cover_preview_size)
    ui.comic_thumbs[job.id] = (job.cover_page, thumb)
    ui.queue_thumbnails.pop(job.id, None)
    if ui.current == job.id:
        ui.preview_cover()
    ui.refresh_job(job)
