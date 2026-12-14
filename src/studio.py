# SPDX-License-Identifier: AGPL-3.0-only
"""Desktop-specific commands for the book queue and its two editing contexts."""

from pathlib import Path
import copy, re, threading, zipfile, tkinter as tk
from tkinter import filedialog, ttk, messagebox
from PIL import ImageTk
from ui_widgets import SoftButton, SlimScrollbar
from core import output_stem
from naming import BOOK_NAMES, COMIC_NAMES, SECTION_NAMES, apply_name, comic_name, section_name
from comics import sections_for, section_of
from settings_dialog import centered_geometry, work_area
from layout_widgets import SegmentedControl
from appearance import (
    PAPER as WHITE,
    INK,
    MUTED,
    BLUE,
    FONT,
    CHROME,
    LINE,
    PICKED,
    Transition,
    icon,
)


def reveal(win):
    """Fade in without moving the target or blocking input."""
    transition = Transition(win)
    win.attributes("-alpha", 0.84)
    win.deiconify()
    win.lift()
    win.update_idletasks()
    transition.run(115, lambda t: win.attributes("-alpha", 0.84 + 0.16 * t))


def return_focus(win, target):
    def focus():
        if target.winfo_exists() and target.winfo_viewable() and target.grab_current() is None:
            target.focus_set()

    def restore(event):
        if event.widget == win and target and target.winfo_exists():
            target._root().after_idle(focus)

    win.bind("<Destroy>", restore, add="+")


def popup(anchor, rows, position=None):
    root = anchor.winfo_toplevel()
    s = float(root.tk.call("tk", "scaling")) / (96 / 72)
    gap = round(5 * s)
    menu = tk.Toplevel(root, bg=LINE)
    menu.withdraw()
    menu.transient(root)
    menu.overrideredirect(True)
    return_focus(menu, anchor)
    panel = tk.Frame(menu, bg=WHITE, padx=gap, pady=gap)
    panel.pack(fill="both", expand=True, padx=1, pady=1)

    def dismiss(event=None):
        if menu.winfo_exists():
            menu.grab_release()
            menu.destroy()
            # Closing the borderless popup can leave Windows without an active child.
            if event is not None and event.keysym == "Escape" and anchor.winfo_viewable():
                anchor.focus_force()
        return "break"

    def choose(fn):
        dismiss()
        root.after_idle(fn)
        return "break"

    def move(delta):
        focus = menu.focus_get()
        index = options.index(focus) if focus in options else 0
        options[(index + delta) % len(options)].focus_set()
        return "break"

    options = []
    for entry in rows:
        label, fn = entry[:2]
        if not label:
            tk.Frame(panel, bg=LINE, height=1).pack(fill="x", pady=gap, padx=gap)
            continue
        glyph = entry[2] if len(entry) > 2 else None
        row = tk.Label(
            panel,
            text=("  " if glyph else "") + label + "   ",
            font=(FONT, 10),
            bg=WHITE,
            fg=INK,
            anchor="w",
            pady=round(7 * s),
            padx=round(10 * s),
            cursor="hand2",
            takefocus=1,
        )
        if glyph:
            row.configure(image=icon(row, glyph), compound="left")
        row.pack(fill="x")
        for event in ("<ButtonRelease-1>", "<Return>", "<space>"):
            row.bind(event, lambda e, f=fn: choose(f))
        row.bind("<Enter>", lambda e: e.widget.focus_set())
        row.bind("<FocusIn>", lambda e: e.widget.configure(bg=PICKED, fg=BLUE))
        row.bind("<FocusOut>", lambda e: e.widget.configure(bg=WHITE, fg=INK))
        options.append(row)
    menu.bind("<Down>", lambda e: move(1))
    menu.bind("<Up>", lambda e: move(-1))
    menu.bind("<Home>", lambda e: options[0].focus_set())
    menu.bind("<End>", lambda e: options[-1].focus_set())
    menu.bind("<Escape>", dismiss)
    menu.bind("<ButtonPress-1>", lambda e: dismiss() if e.widget == menu else None)
    menu.bind(
        "<FocusOut>",
        lambda e: menu.after_idle(
            lambda: dismiss() if menu.winfo_exists() and menu.focus_displayof() is None else None
        ),
    )
    menu.update_idletasks()
    w = max(anchor.winfo_width() if not position else 0, menu.winfo_reqwidth())
    h = menu.winfo_reqheight()
    x, y = position or (anchor.winfo_rootx(), anchor.winfo_rooty() + anchor.winfo_height() + gap)
    left, top, right, bottom = work_area(root)
    left = max(left, root.winfo_rootx() + gap)
    right = min(right, root.winfo_rootx() + root.winfo_width() - gap)
    x = max(left, min(x, right - w))
    if y + h > min(bottom, root.winfo_rooty() + root.winfo_height()):
        above = (y if position else anchor.winfo_rooty()) - h - gap
        if above >= top:
            y = above
    y = max(top, min(y, bottom - h))
    menu.geometry(f"{w}x{h}{x:+d}{y:+d}")
    reveal(menu)
    menu.grab_set()
    options[0].focus_set()
    return menu


def sheet(ui, title, width=510):
    win = tk.Toplevel(ui.root, bg=WHITE)
    win.withdraw()
    win.title(title)
    win.transient(ui.root)
    return_focus(win, ui.root.focus_get())
    win.resizable(False, False)
    win.bind("<Escape>", lambda e: win.destroy())
    content = tk.Frame(win, bg=WHITE, padx=int(20 * ui.ui_scale), pady=int(16 * ui.ui_scale))
    content.pack(fill="both", expand=True)
    tk.Label(content, text=title, fg=INK, bg=WHITE, font=(FONT, 14, "bold")).pack(
        anchor="w", pady=(0, 10)
    )
    footer = tk.Frame(win, bg=CHROME, padx=round(20 * ui.ui_scale), pady=round(12 * ui.ui_scale))
    footer.pack(side="bottom", fill="x", before=content)
    tk.Frame(win, bg=LINE, height=1).pack(side="bottom", fill="x", before=content)

    def action(label, fn, primary=False):
        button = SoftButton(footer, label, fn, primary=primary, height=33)
        button.pack(side="right", padx=(8, 0))
        return button

    def show():
        win.update_idletasks()
        w, h, x, y = centered_geometry(
            ui.root, max(int(width * ui.ui_scale), win.winfo_reqwidth()), win.winfo_reqheight() + 4
        )
        win.geometry(f"{w}x{h}{x:+d}{y:+d}")
        reveal(win)
        win.grab_set()
        win.focus_set()

    return win, content, action, show


def hint(panel, text):
    scale = float(panel.tk.call("tk", "scaling")) / (96 / 72)
    tk.Label(
        panel,
        anchor="w",
        justify="left",
        bg=WHITE,
        fg=MUTED,
        font=(FONT, 10),
        text=text,
        wraplength=int(458 * scale),
    ).pack(anchor="w", fill="x", pady=5)


def naming_rules(ui, comic=False):
    if ui.busy:
        return
    win, body, action, show = sheet(ui, "文件夹与压缩包命名" if comic else "文件名格式", 524)
    job = ui.current_job()
    if job and (job.kind == "comic") != comic:
        job = None
    key = "comic_name" if comic else "book_name"
    s = ui.ui_scale
    include = tk.BooleanVar(win, False)
    preview = tk.StringVar(win)
    effect = tk.StringVar(win)

    def field(label, options, initial):
        tk.Label(body, bg=WHITE, fg=INK, font=(FONT, 10, "bold"), text=label).pack(
            anchor="w", pady=(round(10 * s), round(6 * s))
        )
        keys = list(options)
        switch = SegmentedControl(body, tuple(options.values()), lambda _: describe(), s)
        switch.position_at(keys.index(initial) if initial in keys else 0)
        switch.pack(anchor="w")
        return switch, lambda: keys[switch.selected]

    first, mode = field(
        "文件夹名或压缩包名" if comic else "小说文件名",
        COMIC_NAMES if comic else BOOK_NAMES,
        ui.settings.get(key, "auto"),
    )
    if comic:
        _, sections = field("分篇名称", SECTION_NAMES, ui.settings.get("section_rule", "clean"))

    example = tk.Frame(
        body,
        bg=CHROME,
        padx=round(13 * s),
        pady=round(10 * s),
        highlightthickness=1,
        highlightbackground=LINE,
    )
    example.pack(fill="x", pady=round(16 * s))
    tk.Label(
        example,
        textvariable=preview,
        anchor="w",
        justify="left",
        bg=CHROME,
        fg=INK,
        font=(FONT, 10),
        wraplength=round(440 * s),
    ).pack(fill="x")

    def describe():
        if comic:
            name, author = comic_name("824752-[松月] 海岸印象 [彩版]", mode())
            section = section_name("(C94) 海岸印象 1", sections())
            preview.set(f"示例书名    {name}\n作者           {author}       分篇    {section}")
        else:
            examples = {
                "auto": "示例文件    《渡口来信》作者：林舟.txt\n识别结果    书名  渡口来信    ·    作者  林舟",
                "title": "示例文件    渡口来信.txt    ·    书内署名  林舟 著\n识别结果    书名  渡口来信    ·    作者  林舟",
                "title_author": "示例文件    渡口来信 - 林舟.txt\n识别结果    书名  渡口来信    ·    作者  林舟",
                "author_title": "示例文件    林舟 - 渡口来信.txt\n识别结果    书名  渡口来信    ·    作者  林舟",
            }
            preview.set(examples[mode()])
        if include.get():
            effect.set("将更新当前漫画的名称和分篇。" if comic else "已手填的作者会保留。")
        elif comic:
            effect.set("导入时使用，保留原文件名和目录名。")
        else:
            effect.set("新导入的 EPUB 和 MOBI 优先使用书内信息。")

    if not comic:
        tk.Label(
            body,
            text="作者自动识别，缺失时可在“编辑信息”中补充。",
            anchor="w",
            justify="left",
            bg=WHITE,
            fg=INK,
            font=(FONT, 10),
            wraplength=round(470 * s),
        ).pack(fill="x", pady=(0, round(8 * s)))
    if job:
        ttk.Checkbutton(
            body,
            text="同时应用到当前漫画" if comic else "同时应用到当前书籍",
            variable=include,
            command=describe,
        ).pack(anchor="w")
    tk.Label(
        body,
        textvariable=effect,
        anchor="w",
        justify="left",
        bg=WHITE,
        fg=MUTED,
        font=(FONT, 9),
        wraplength=round(470 * s),
    ).pack(fill="x", pady=(round(5 * s), 0))
    describe()

    def save():
        changes = {key: mode()}
        if comic:
            changes["section_rule"] = sections()
        if include.get():
            if ui.current_job() is not job or ui.busy:
                messagebox.showwarning("当前任务已变化", "请重新选择要更新的书籍。", parent=win)
                return
            candidate = copy.copy(job)
            try:
                apply_name(candidate, mode(), refresh=True)
            except Exception as exc:
                messagebox.showerror("无法识别", str(exc), parent=win)
                return
        before = ui.settings.copy()
        ui.settings.update(changes)
        if ui.persist() is False:
            ui.settings.clear()
            ui.settings.update(before)
            messagebox.showerror(
                "保存失败", "无法写入偏好设置，请检查配置目录的写入权限后重试。", parent=win
            )
            return
        if include.get():
            if comic:
                job.section_rule = sections()
            ui.title.set(candidate.title)
            ui.author.set(candidate.author)
            ui.save_fields(from_rule=True)
            job.author_source = candidate.author_source
            ui.prepare_job(job)
        win.destroy()
        target = "漫画" if comic else "书籍"
        ui.status.set(
            f"已保存并应用到当前{target}" if include.get() else f"已保存，导入新{target}时生效"
        )

    action("保存", save, True)
    action("取消", win.destroy)
    show()
    first.focus_set()
    win.bind("<Return>", lambda event: save())


def book_menu(ui):
    popup(
        ui.import_files_button,
        [
            ("选择书籍文件…        Ctrl+O", ui.add_files, "document"),
            ("选择书籍文件夹…", ui.add_folder, "folder"),
            ("", None),
            ("文件名格式…", lambda: naming_rules(ui), "edit"),
        ],
    )


def comic_menu(ui, anchor=None):
    from desktop import import_comic

    def archives():
        from comics import ARCHIVE_MASK

        paths = filedialog.askopenfilenames(
            parent=ui.root,
            title="选择多个漫画压缩包合订为一本",
            filetypes=[("漫画压缩包", ARCHIVE_MASK)],
        )
        if paths:
            ui.add_paths(paths, comics_only=True, merge_archives=True)

    return popup(
        anchor or ui.comic_button,
        [
            ("图片文件夹 · 分别成书…", lambda: import_comic(ui, True), "folder"),
            ("漫画压缩包 · 分别成书…", lambda: import_comic(ui, False), "archive"),
            ("", None),
            ("合订文件夹为一本…", lambda: import_comic(ui, True, True), "join"),
            ("合订多个压缩包为一本…", archives, "join"),
            ("", None),
            ("文件夹与压缩包命名…", lambda: naming_rules(ui, True), "edit"),
        ],
    )


def duplicate_notice(ui, ids):
    if not ids or ui.busy or ui.closing:
        return
    dest = Path(ui.output.get())
    fmt = ".epub" if ui.epub.get() else ".mobi"
    matches = {}
    for job in ui.jobs:
        if job.id not in ids:
            continue
        stem = output_stem(job)
        file = dest / (stem + fmt)
        try:
            if not file.is_file() or file.samefile(job.path):
                continue
            if fmt == ".epub":
                with zipfile.ZipFile(file) as z:
                    if "META-INF/container.xml" not in z.NameToInfo:
                        continue
            else:
                with file.open("rb") as f:
                    if f.read(68)[60:68] != b"BOOKMOBI":
                        continue
            matches[job.id] = file.name
        except OSError, zipfile.BadZipFile:
            continue
    if not matches:
        return
    win, panel, action, show = sheet(ui, f"已有 {len(matches)} 本同名电子书")
    hint(panel, f"同名 {fmt[1:].upper()} 已存在。再次转换会另存一份。")
    box = tk.Listbox(
        panel, height=min(6, len(matches)), bd=0, bg="#F3F6FA", fg=INK, font=(FONT, 10)
    )
    box.pack(fill="x", pady=8)
    for name in matches.values():
        box.insert("end", name)
    hint(panel, str(dest))

    def remove():
        win.destroy()
        ui.remove_jobs(set(matches))
        ui.status.set(f"已移除 {len(matches)} 本同名任务，原书和成品均已保留")

    action("从列表移除", remove, True)
    action("留在列表", win.destroy)
    show()


def repair(ui, key, line=None, attempt=0):
    if ui.busy or key in ui.preparing or key in ui.directory_errors or ui.closing:
        return
    from chapter_check import candidates, read_missing, corrected_title
    from outline import _refresh, merge_heading

    job = next((x for x in ui.jobs if x.id == key), None)
    items = ui.chapter_alerts.get(key, [])
    if not job or not items:
        return
    if not attempt:
        ui.workspace_tabs.select(0)
        ui.follow_current_book(key)
    if key != ui.current or ui.root.grab_current():
        return
    book = ui.parsed
    if not book:
        if attempt < 100:
            ui.root.after(100, lambda: repair(ui, key, line, attempt + 1))
        else:
            ui.status.set("目录未载入，请重新识别")
        return
    pos = next((i for i, x in enumerate(items) if x.line == line), 0)
    issue = items[pos]
    cs = book.chapters
    if issue.index >= len(cs) or cs[issue.index].line != issue.line:
        ui.status.set("目录已变化，请重新识别")
        return
    ch = cs[issue.index]
    ui.preview_lines[key] = ch.line
    ui.issue_target = key
    ui.display_book(book)
    win, panel, action, show = sheet(ui, "核对章节", 560)
    nav = tk.Frame(panel, bg=WHITE)
    nav.pack(fill="x")

    def move(n):
        win.destroy()
        repair(ui, key, items[n].line)

    for label, target in [("上一项", pos - 1), ("下一项", pos + 1)]:
        btn = SoftButton(nav, label, lambda i=target: move(i), height=30)
        btn.pack(side="left", padx=(0, 6))
        if not 0 <= target < len(items):
            btn.state(["disabled"])
    tk.Label(nav, text=f"{pos+1} / {len(items)}", bg=WHITE, fg=MUTED, font=(FONT, 10)).pack(
        side="right"
    )
    hint(panel, issue.message)
    outline = tk.Frame(panel, bg=CHROME, padx=10, pady=6)
    outline.pack(fill="x", pady=(4, 10))
    for i in (issue.left, issue.index, issue.index + 1):
        if i >= len(cs):
            continue
        title = cs[i].title
        title = title[:32] + ("…" if len(title) > 32 else "")
        tk.Label(
            outline,
            text=title,
            anchor="w",
            font=(FONT, 10, "bold" if i == issue.index else "normal"),
            bg=CHROME,
            fg=BLUE if i == issue.index else INK,
        ).pack(fill="x", pady=3)

    def keep():
        win.destroy()
        ui.acknowledged.setdefault(key, set()).add(issue.message)
        items.remove(issue)
        ui.quality[key] = [s for s in ui.quality[key] if s != issue.message]
        ui.refresh_job(job)
        ui.workspace_tabs.select(2)
        ui.status.set("已保留原文，重新识别时会再次检查")

    def changed(text):
        win.destroy()
        ui.workspace_tabs.select(2)
        _refresh(ui, job, text, ch.line)

    def restore():
        job.recovered = sorted(set(job.recovered + found))
        changed(f"已找回 {len(found)} 个标题")

    def add():
        path = filedialog.askopenfilename(
            parent=win, title=f"选择第 {issue.start} 章", filetypes=[("章节正文", "*.txt")]
        )
        if not path:
            return
        try:
            record = read_missing(path, issue.start)
        except Exception as exc:
            messagebox.showerror("无法补入章节", str(exc), parent=win)
            return
        job.supplements.setdefault(str(ch.line), []).append(record)
        changed(f"已补入第 {issue.start} 章")

    def rename():
        title = name.get().strip()
        if title and title != ch.title:
            job.chapter_titles[str(ch.line)] = title
            changed("已更正章节标题")

    def merge():
        win.destroy()
        ui.workspace_tabs.select(2)
        merge_heading(ui, job, ch, cs[issue.index - 1].line)

    if book.encoding not in ("EPUB", "MOBI") and ch.line > 0:
        name = tk.StringVar(
            win, corrected_title(ch.title, issue.start) if issue.kind == "number" else ch.title
        )
        editor = tk.Frame(panel, bg=WHITE)
        editor.pack(fill="x", pady=(0, 4))
        entry = ttk.Entry(editor, textvariable=name)
        entry.pack(side="left", fill="x", expand=True)
        button = SoftButton(
            editor,
            "更正标题" if issue.kind != "number" else f"改为第 {issue.start} {issue.unit}",
            rename,
            primary=issue.kind == "number",
            height=32,
        )
        button.pack(side="right", padx=(8, 0))

        def sync(*_):
            value = name.get().strip()
            button.state(["!disabled"] if value and value != ch.title else ["disabled"])
            if issue.kind == "number":
                button.configure(
                    text=(
                        f"改为第 {issue.start} {issue.unit}"
                        if value == corrected_title(ch.title, issue.start)
                        else "更正标题"
                    )
                )

        name.trace_add("write", sync)
        sync()
        entry.bind("<Return>", lambda _: rename())
        if issue.kind == "gap" and issue.unit == "章":
            found = (
                [n for n in candidates(cs, issue) if n not in job.body_lines]
                if job.rule.startswith("自动")
                else []
            )
            if found:
                action("恢复漏识别标题", restore, True)
            else:
                action("补入单章 TXT…", add, True)
        if cs[issue.index - 1].kind == "chapter" and str(ch.line) not in job.supplements:
            action("并回上一章", merge, issue.kind == "body")
    else:
        hint(panel, "保留原书目录，可在整理页查看正文。")
    action("保留原文", keep)
    action("查看正文", win.destroy)
    show()


def sort_sections(ui):
    job = ui.current_job()
    book = ui.parsed
    if ui.busy or not job or job.kind != "comic" or not book or book.encoding != "漫画":
        return
    entries = sections_for(job, book)
    if len(entries) < 2:
        ui.status.set("当前漫画只有一篇，无需排序")
        return
    groups = [(section_of(book.chapters[p - 1].text), name) for p, name in entries.items()]
    win, panel, action, show = sheet(ui, "分篇排序", 570)
    hint(panel, "拖动分篇调整顺序，也可用 Alt + ↑ / ↓。")
    host = tk.Frame(panel, bg=WHITE)
    host.pack(fill="both", expand=True, pady=10)
    box = tk.Listbox(
        host,
        bd=0,
        highlightthickness=1,
        highlightbackground=LINE,
        highlightcolor="#98BDEF",
        activestyle="none",
        font=(FONT, 11),
        fg=INK,
        bg="#FAFBFD",
        selectbackground=PICKED,
        selectforeground=INK,
        height=min(11, len(groups)),
        exportselection=False,
    )
    scroll = SlimScrollbar(host, command=box.yview)
    scroll.pack(side="right", fill="y")
    box.configure(yscrollcommand=scroll.set)
    box.pack(side="left", fill="both", expand=True)

    def refresh(index):
        box.delete(0, "end")
        for n, (_, name) in enumerate(groups, 1):
            box.insert("end", f"  {n:02}    {name}")
        box.selection_set(index)
        box.activate(index)
        box.see(index)

    refresh(0)

    def move(delta):
        if not box.curselection():
            return
        old = box.curselection()[0]
        new = max(0, min(len(groups) - 1, old + delta))
        groups.insert(new, groups.pop(old))
        refresh(new)
        return "break"

    def drag(e):
        if box.curselection():
            move(box.nearest(e.y) - box.curselection()[0])
        return "break"

    box.bind("<B1-Motion>", drag)
    box.bind("<Alt-Up>", lambda e: move(-1))
    box.bind("<Alt-Down>", lambda e: move(1))

    def commit(natural=False):
        job.section_order = [] if natural else [k for k, _ in groups]
        if job.pinned_page:
            order = {k: n for n, k in enumerate(job.section_order)}
            if not natural:
                pages = sorted([c.text for c in book.chapters], key=lambda s: order[section_of(s)])
                job.cover_page = pages.index(job.pinned_page) + 1
        ui.preview_lines[job.id] = 1
        ui.comic_thumbs.pop(job.id, None)
        ui.queue_thumbnails.pop(job.id, None)
        win.destroy()
        ui.prepare_job(job)

    action("应用排序", commit, True)
    action("自然顺序", lambda: commit(True))
    action("下移", lambda: move(1))
    action("上移", lambda: move(-1))
    show()
    box.focus_set()


def cover_menu(ui):
    import desktop

    job = ui.current_job()
    if not job:
        return
    actions = [
        (
            "仅搜索这本漫画" if job.kind == "comic" else "仅搜索这本小说",
            lambda: (
                search(ui, choose=True)
                if job.kind == "comic"
                else ui.prepare_all(current_only=True)
            ),
        )
    ]
    if ui.queue_cover_label(job) == "封面待确认":
        actions.append(("选择候选封面…", lambda: pending_cover(ui, job.id)))
    actions.extend(
        [
            ("搜索勾选的同类书籍", lambda: ui.prepare_all(selected_only=True, category=job.kind)),
            ("查看当前封面", lambda: desktop.show_cover(ui)),
        ]
    )
    if job.kind == "comic":
        actions.extend(
            [
                ("在 EH 搜索…", lambda: online_link(ui, True, eh=True)),
                ("按书名搜索…", lambda: online_link(ui, True)),
                ("从链接获取…", lambda: online_link(ui)),
                ("提取内附封面…", lambda: search(ui, choose=True, local_only=True)),
                ("从当前页取封面…", lambda: page_cover(ui)),
                ("恢复第 1 页封面", lambda: go(ui, 0, True)),
            ]
        )
    else:
        actions.extend(
            [
                ("选择其他封面…", ui.online_cover),
                ("使用文字封面", ui.clear_cover),
            ]
        )
        if ui.parsed and ui.parsed.pictures:
            actions.append(("从书内插图选择…", lambda: choose_figure(ui)))
    actions.extend(
        [
            ("", None),
            ("导入本地封面…", ui.import_cover),
            ("从剪贴板粘贴", ui.paste_cover),
            ("封面与联网设置…", lambda: desktop.settings(ui, "封面与联网")),
        ]
    )
    popup(ui.quick_cover_button, actions)


def choose_figure(ui):
    book = ui.parsed
    if not book or not book.pictures:
        return
    from safe_image import open_image
    from io import BytesIO

    names = list(dict.fromkeys(book.pictures.values()))
    win, panel, action, show = sheet(ui, "从书内插图选择封面", 430)
    current = [0]
    picture = tk.Label(panel, bg=WHITE)
    picture.pack()
    label = tk.Label(panel, bg=WHITE, fg=MUTED, font=(FONT, 10))
    label.pack()

    def read():
        from ebooks import open_book
        from contextlib import contextmanager

        @contextmanager
        def source():
            if book.encoding in ("EPUB", "MOBI"):
                with open_book(book.media_source) as (archive, *_):
                    yield archive
            else:
                with zipfile.ZipFile(book.media_source) as archive:
                    yield archive

        with source() as z:
            name = names[current[0]]
            if z.getinfo(name).file_size > 20_000_000:
                raise ValueError("封面图片超过 20 MB")
            return open_image(BytesIO(z.read(name)))

    def display(n):
        current[0] = n % len(names)
        try:
            with read() as im:
                im.thumbnail((int(250 * ui.ui_scale), int(270 * ui.ui_scale)))
                picture.image = ImageTk.PhotoImage(im)
                picture.configure(image=picture.image, text="")
        except Exception:
            picture.configure(image="", text="该插图暂时无法预览，请更换图片")
        label.configure(text=f"{current[0]+1} / {len(names)}")

    def use():
        try:
            with read() as im:
                ui.assign_local_image(im, "书内插图")
        except Exception as exc:
            messagebox.showerror("无法选用插图", str(exc), parent=win)
            return
        win.destroy()

    action("设为封面", use, True)
    action("下一张", lambda: display(current[0] + 1))
    action("上一张", lambda: display(current[0] - 1))
    display(0)
    show()


def page_cover(ui):
    from comics import preview_job

    job = ui.current_job()
    selected = ui.chapter_tree.selection()
    if (
        ui.busy
        or not job
        or job.kind != "comic"
        or not selected
        or not ui.parsed
        or ui.parsed.encoding != "漫画"
    ):
        ui.status.set("请先选择一页漫画")
        return
    index = ui.outline_nodes[selected[0]]["start"]
    member = ui.parsed.chapters[index].text
    win, panel, action, show = sheet(ui, f"从第 {index+1} 页取封面", 480)
    preview = tk.Label(panel, bg=WHITE, fg=MUTED, text="正在读取原图…")
    preview.pack(pady=8)
    future = ui.analysis_pool.submit(preview_job, copy.deepcopy(job), member, (3600, 2700))
    image = None
    choice = 0

    def section(n):
        w, h = image.size
        if not n:
            return image.copy()
        return image.crop((0, 0, w // 2, h) if n == 1 else (w // 2, 0, w, h))

    def draw(n):
        nonlocal choice
        choice = n
        with section(n) as im:
            im.thumbnail((int(420 * ui.ui_scale), int(274 * ui.ui_scale)))
            preview.image = ImageTk.PhotoImage(im)
        preview.configure(text="", image=preview.image)

    def save():
        if image is None or job is not ui.current_job() or ui.busy:
            return
        if not choice:
            go(ui, index, True)
        else:
            name = f"第 {index+1} 页" + ("左半页" if choice == 1 else "右半页")
            try:
                with section(choice) as im:
                    im.thumbnail((1800, 2700))
                    ui.assign_local_image(im, name)
            except (ValueError, OSError) as exc:
                messagebox.showerror("封面未保存", str(exc), parent=win)
                return
            ui.status.set(f"封面已设为{name}")
        win.destroy()

    def ready():
        nonlocal image
        if not win.winfo_exists():
            return
        if not future.done():
            win.after(65, ready)
            return
        try:
            image = future.result()
        except Exception:
            win.destroy()
            ui.status.set("无法读取此页，请重新识别")
            return
        draw(0)
        if image.width > image.height:
            parts = SegmentedControl(panel, ("整页", "左半页", "右半页"), draw, ui.ui_scale)
            parts.position_at(0)
            parts.pack(pady=6)
            hint(panel, "仅裁切封面，正文保留整页。")
        save_button.state(["!disabled"])
        show()

    save_button = action("设为封面", save, True)
    save_button.state(["disabled"])
    action("取消", win.destroy)
    show()
    win.after(20, ready)


def online_link(ui, by_name=False, *, eh=False):
    job = ui.current_job()
    if not job or ui.busy:
        return
    from eh_search import work_name

    title = "在 EH 搜索" if eh else ("按书名搜索" if by_name else "从链接获取封面")
    win, panel, action, show = sheet(ui, title)
    hint(
        panel,
        "画廊编号或作品名" if eh else ("漫画名称" if by_name else "EH 画廊链接或 HTTPS 图片地址"),
    )
    value = tk.StringVar(win, work_name(job.title) if by_name else "")
    entry = ttk.Entry(panel, textvariable=value)
    entry.pack(fill="x", pady=8)
    if eh:
        hint(panel, "作者或社团（选填）")
        credit = tk.StringVar(win, job.author)
        ttk.Entry(panel, textvariable=credit).pack(fill="x", pady=8)
    error = tk.StringVar(win)
    tk.Label(panel, textvariable=error, bg=WHITE, fg="#BD431B", anchor="w").pack(fill="x")

    def submit():
        text = value.get().strip()
        if not text or (not by_name and not text.startswith("https://")):
            error.set(
                "请输入画廊编号或作品名"
                if eh
                else ("请输入漫画名称" if by_name else "请粘贴以 https:// 开头的链接")
            )
            entry.focus_set()
            return
        author = credit.get().strip() if eh else None
        win.destroy()
        search(
            ui,
            choose=True,
            keyword=text if by_name else "",
            link="" if by_name else text,
            eh_author=author,
        )

    action("搜索" if by_name else "获取封面", submit, True)
    action("取消", win.destroy)
    show()
    entry.focus_set()
    entry.selection_range(0, "end")
    win.bind("<Return>", lambda _: submit())


def search(ui, choose=False, link="", *, keyword="", local_only=False, eh_author=None):
    job = ui.current_job()
    if ui.busy or not job:
        return
    if not choose and not link and not keyword and not local_only:
        ui.prepare_all(category=job.kind)
        return
    if job.kind != "comic":
        ui.online_cover()
        return
    if getattr(ui, "search_token", None):
        return
    ui.search_token = token = object()
    ui.status.set("正在读取内附封面…" if local_only else "正在搜索漫画封面…")
    snapshot = copy.deepcopy(job)
    pages = (
        tuple(c.text for c in ui.parsed.chapters)
        if ui.parsed and ui.parsed.encoding == "漫画"
        else ()
    )
    ui.quick_cover_button.state(["disabled"])
    ui.cover_menu_button.state(["disabled"])

    def work():
        from comic_covers import find, CoverLookupError

        try:
            rows = find(
                snapshot.title,
                snapshot.author,
                link,
                job=snapshot,
                pages=pages,
                keyword=keyword,
                local_only=local_only,
                eh_author=eh_author,
                online=not local_only,
            )
            error = ""
        except CoverLookupError as exc:
            rows = []
            error = str(exc)
        except Exception:
            rows = []
            error = "封面读取失败，请检查来源或稍后重试"
        ui.events.put(("studio_search", token, snapshot, rows, choose, error))

    threading.Thread(target=work, daemon=True).start()


def pending_cover(ui, key):
    if ui.busy or getattr(ui, "search_token", None):
        return
    if not ui.follow_current_book(key):
        return
    job = ui.current_job()
    if ui.queue_cover_label(job) != "封面待确认":
        return
    ui.search_token = token = object()
    receive_search(ui, token, copy.deepcopy(job), ui.cover_results[key]["choices"], True, "")


def receive_search(ui, token, snapshot, rows, choose, error):
    if getattr(ui, "search_token", None) is not token:
        return
    ui.search_token = None
    if ui.closing:
        return
    ui.update_start()
    job = ui.current_job()
    if ui.busy or not job or job.id != snapshot.id:
        return

    def identity(item):
        return (
            item.title,
            item.author,
            item.cover_path,
            item.pinned_page,
            item.cover_page,
            item.section_order,
        )

    if identity(job) != identity(snapshot) or ui.root.grab_current():
        ui.status.set("已保留当前封面")
        return

    def use(row):
        if ui.current_job() is not job or ui.busy or identity(job) != identity(snapshot):
            return
        if row.page:
            if ui.parsed and ui.parsed.encoding == "漫画" and row.page <= len(ui.parsed.chapters):
                go(ui, row.page - 1, True)
                ui.status.set(f"已选用第 {row.page} 页原图 · {row.provider}")
            else:
                ui.status.set("请等页面加载完成后再试")
            return
        ui.cover_results.pop(job.id, None)
        job.cover_path = row.path
        job.cover_source = row.provider + " · " + row.label
        job.cover_mode = "image"
        job.pinned_page = ""
        job.status = "待转换"
        ui.preview_cover()
        ui.refresh_job(job)
        ui.status.set(f"已应用 {row.provider} 封面")

    if not rows:
        ui.status.set(error or "没有找到匹配的封面，可换个书名再试")
        return
    if not choose and rows[0].score >= 3 and (len(rows) == 1 or rows[0].score > rows[1].score):
        use(rows[0])
        return
    ui.status.set("已找到漫画封面")
    win, panel, action, show = sheet(ui, "选择漫画封面", 520)
    from safe_image import open_image

    hint(panel, job.title[:70] + ("…" if len(job.title) > 70 else ""))
    host = tk.Frame(panel, bg=WHITE)
    host.pack(pady=8)
    options = []

    selected = [0]

    def pick(index):
        selected[0] = index % len(options)
        for i, (tile, _) in enumerate(options):
            active = i == selected[0]
            tile.configure(
                bg=PICKED if active else CHROME, highlightbackground=BLUE if active else LINE
            )
        options[selected[0]][0].focus_set()
        return "break"

    def confirm():
        win.destroy()
        use(options[selected[0]][1])

    for row in rows:
        try:
            with open_image(row.path) as im:
                im.thumbnail((int(ui.ui_scale * 132), int(ui.ui_scale * 178)))
                photo = ImageTk.PhotoImage(im)
        except OSError, ValueError:
            continue
        detail = f"原图 · 第 {row.page} 页" if row.page else f"{row.width} × {row.height}"
        title = row.label[:11] + ("…" if len(row.label) > 11 else "")
        by = row.author[:9] + ("…" if len(row.author) > 9 else "") if row.author else row.provider
        caption = ([title] if row.label != job.title else []) + [by, detail]
        if row.provider == "EH":
            caption.insert(-1, row.match)
        tile = tk.Label(
            host,
            bg=CHROME,
            fg=INK,
            font=(FONT, 9),
            image=photo,
            compound="top",
            text="\n".join(caption),
            cursor="hand2",
            padx=4,
            pady=8,
            takefocus=1,
            highlightthickness=2,
            highlightbackground=LINE,
            highlightcolor=BLUE,
            wraplength=int(ui.ui_scale * 136),
        )
        tile.image = photo
        if row.provider == "EH":
            from layout_widgets import Tooltip

            Tooltip(tile, row.label)
        tile.pack(side="left", fill="y", padx=4)
        index = len(options)
        options.append((tile, row))
        tile.bind("<Button-1>", lambda e, i=index: pick(i))
        tile.bind("<space>", lambda e, i=index: pick(i))
        tile.bind("<Return>", lambda e, i=index: (pick(i), confirm()))
        tile.bind("<Double-1>", lambda e, i=index: (pick(i), confirm()))
        tile.bind("<Right>", lambda e, i=index: pick(i + 1))
        tile.bind("<Left>", lambda e, i=index: pick(i - 1))
    if not options:
        win.destroy()
        ui.status.set("封面已失效，请重新搜索")
        return
    action("设为封面", confirm, True)
    action("取消", win.destroy)
    action("重新搜索…", lambda: (win.destroy(), online_link(ui, True, eh=rows[0].provider == "EH")))
    show()
    pick(0)


def go(ui, index, cover=False):
    if not ui.parsed or not ui.parsed.chapters:
        return
    tree = ui.chapter_tree
    item = str(max(0, min(index, len(ui.parsed.chapters) - 1)))
    if not tree.exists(item):
        return
    tree.selection_set(item)
    tree.focus(item)
    tree.see(item)
    if cover:
        import desktop

        desktop.select_cover(ui)


def step(ui, delta):
    if ui.parsed:
        selected = ui.chapter_tree.selection()
        pos = ui.outline_nodes.get(selected[0], {}).get("start", 0) if selected else 0
        go(ui, pos + delta)


def update(ui):
    job = ui.current_job()
    comic = bool(job and job.kind == "comic")
    ui.clear_button.state(["disabled"] if not ui.jobs or ui.busy else ["!disabled"])
    if ui.busy:
        ui.stop_button.grid()
        ui.progress_box.grid()
    else:
        ui.stop_button.grid_remove()
        ui.progress_box.grid_remove()
    if ui.jobs:
        ui.metadata_bar.grid()
        ui.metadata_rule.grid()
    else:
        ui.metadata_bar.grid_remove()
        ui.metadata_rule.grid_remove()
    if getattr(ui, "search_token", None):
        ui.quick_cover_button.state(["disabled"])
        ui.cover_menu_button.state(["disabled"])
    ui.summary_title.set(job.title if job else "书籍与漫画转换")
    ui.book_summary.set(
        "  ·  ".join(value for value in (job.author if job else "", ui.preview_info.get()) if value)
    )
    if comic:
        ui.sort_button.state(
            ["disabled"]
            if ui.busy
            or not ui.parsed
            or ui.parsed.encoding != "漫画"
            or len(sections_for(job, ui.parsed)) < 2
            else ["!disabled"]
        )
    elif job and Path(job.path).suffix.lower() in (".epub", ".mobi"):
        for btn in ui.outline_buttons:
            btn.state(["disabled"])
    ui.position.set("")
    if job and ui.parsed:
        current = ui.chapter_tree.selection()
        if current:
            ix = ui.outline_nodes.get(current[0], {}).get("start", 0)
            ui.position.set(f"{ix+1}  /  {len(ui.parsed.chapters)}")
    if not ui.jobs:
        ui.welcome.place(x=0, y=0, relwidth=1, relheight=1)
        ui.welcome.lift()
    else:
        ui.welcome.place_forget()
