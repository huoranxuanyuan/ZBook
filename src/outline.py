# SPDX-License-Identifier: AGPL-3.0-only
"""Editable full-book / volume / chapter navigation for the desktop workspace."""

import tkinter as tk
from core import chapter_totals


def _editable(ui):
    job = ui.current_job()
    return job if job and ui.parsed and not ui.busy and job.id not in ui.preparing else None


def render_outline(ui, book):
    ui.parsed = book
    job = ui.current_job()
    if not job:
        return
    tree = ui.chapter_tree
    ui.outline_nodes = {}
    tree.delete(*tree.get_children())
    chapters = book.chapters
    if job.kind == "comic":
        from comics import sections_for

        sections = sections_for(job, book)
        parent = ""
        for index, chapter in enumerate(chapters):
            if len(sections) > 1 and index + 1 in sections:
                parent = "part" + str(index)
                tree.insert(
                    "",
                    "end",
                    iid=parent,
                    text=sections[index + 1],
                    values=(index + 1,),
                    open=False,
                    tags=("volume",),
                )
                ui.outline_nodes[parent] = {"kind": "part", "start": index, "end": index + 1}
            item = str(index)
            tree.insert(parent, "end", iid=item, text=f"第 {index+1} 页", values=(index + 1,))
            ui.outline_nodes[item] = {"kind": "page", "start": index, "end": index + 1}
        item = str(max(0, min(len(chapters), ui.preview_lines.get(job.id, 1)) - 1))
        tree.selection_set(item)
        tree.focus(item)
        tree.see(item)
        show_selection(ui)
        ui.update_start()
        return
    volumes = [index for index, chapter in enumerate(chapters) if chapter.kind == "volume"]
    count, sections = chapter_totals(book)
    ebook = book.encoding in ("EPUB", "MOBI")
    ui.preview_info.set(
        (f"{count} 章 · {sections} 节" if sections else f"{count} 章")
        + (f" · {len(volumes)} 卷" if volumes else "")
        + f" · {book.encoding} · {book.characters:,} 字符"
    )
    ui.notes.set(
        "\n".join(dict.fromkeys(job.notes + book.warnings))
        or "目录已整理。点击卷名展开章节，点击章节预览正文。"
    )
    tree.insert("", "end", iid="full", text="全文", values=("—",), open=True, tags=("full",))
    ui.outline_nodes["full"] = {"kind": "all", "start": 0, "end": len(chapters)}
    parent = None
    hierarchy = {}
    for index, chapter in enumerate(chapters):
        item = str(index)
        if chapter.kind == "volume":
            stop = next((other for other in volumes if other > index), len(chapters))
            tree.insert(
                "full",
                "end",
                iid=item,
                text=chapter.title,
                values=(chapter.line if chapter.line > 0 else "—",),
                open=ebook and len(chapters) <= 75,
                tags=("volume",),
            )
            ui.outline_nodes[item] = {"kind": "volume", "start": index, "end": stop}
            parent = item
        else:
            destination = hierarchy.get(chapter.level - 1) or (None if ebook else parent) or "full"
            tree.insert(
                destination,
                "end",
                iid=item,
                text=chapter.title,
                values=(chapter.line if chapter.line > 0 else "—",),
                open=ebook and len(chapters) <= 75,
                tags=("chapter",),
            )
            ui.outline_nodes[item] = {"kind": chapter.kind, "start": index, "end": index + 1}
        hierarchy = {lvl: node for lvl, node in hierarchy.items() if lvl < chapter.level}
        hierarchy[chapter.level] = item
    previous = ui.preview_lines.get(job.id)
    if previous == 0:
        item = "full"
    else:
        index = next(
            (index for index, chapter in enumerate(chapters) if chapter.line == previous), None
        )
        if index is None and previous is not None:
            index = next(
                (
                    index
                    for index in range(len(chapters) - 1, -1, -1)
                    if 0 < chapters[index].line < previous and chapters[index].kind == "chapter"
                ),
                None,
            )
        if index is None:
            index = next(
                (index for index, chapter in enumerate(chapters) if chapter.kind == "chapter"), 0
            )
        item = str(index) if chapters else "full"
    # Selecting a hidden chapter would auto-open its volume through see().
    locate = getattr(ui, "issue_target", None) == job.id
    if locate:
        ui.issue_target = None
    if volumes and item != "full" and not locate and not ebook:
        parent = tree.parent(item)
        if parent and parent != "full":
            item = parent
        elif previous is None:
            item = str(volumes[0])
    tree.selection_set(item)
    tree.focus(item)
    tree.see(item)
    show_selection(ui)
    ui.update_start()


def show_selection(ui):
    if not ui.parsed:
        return
    selected = ui.chapter_tree.selection()
    if not selected:
        return
    nodes = getattr(ui, "outline_nodes", {})
    ranges = [nodes[item] for item in selected if item in nodes]
    if not ranges:
        return
    indices = sorted({index for node in ranges for index in range(node["start"], node["end"])})
    if not indices:
        return
    first = ui.parsed.chapters[indices[0]]
    job = ui.current_job()
    if job and job.kind == "comic":
        from desktop import show_page

        show_page(ui, job, indices[0])
        return
    if job:
        ui.preview_lines[job.id] = 0 if selected == ("full",) else first.line
    label = (
        "全文 · " + job.title
        if selected == ("full",) and job
        else ui.chapter_tree.item(selected[0], "text")
    )
    if len(selected) > 1:
        label = f"已选 {len(selected)} 个章节"
    ui.preview_title.set(label)
    parts = []
    remaining = 24000
    truncated = False
    for index in indices:
        chapter = ui.parsed.chapters[index]
        include_title = len(indices) > 1 and (index != indices[0] or label != chapter.title)
        text = (chapter.title + "\n\n" if include_title else "") + chapter.text
        if not text:
            continue
        parts.append(text[:remaining])
        remaining -= min(len(text), remaining)
        if remaining <= 0:
            truncated = True
            break
    text = "\n\n".join(parts)
    if ui.parsed.pictures:
        import re

        labels = {s: f"〔插图 {i}〕" for i, s in enumerate(ui.parsed.pictures, 1)}
        text = re.sub(r"〔插图·[0-9a-f]{32}〕", lambda m: labels.get(m[0], m[0]), text)
    if truncated:
        text += "\n\n（仅预览前 24000 字，导出时包含全文）"
    ui.set_text(ui.body, text)
    # Visual indentation only. Preserve literal whitespace, clipboard text and exports.
    if text and not text[0].isspace():
        ui.body.tag_add("paragraph", "1.0", "end-1c")
    ui.update_start()


def _refresh(ui, job, message, line=None):
    if line is not None:
        ui.preview_lines[job.id] = line
    job.status = "正在更新目录"
    ui.outline_messages[job.id] = message
    ui.preview_cover()
    ui.log(message)
    ui.prepare_job(job)


def rename_selection(ui):
    from studio import sheet
    from tkinter import ttk

    job = _editable(ui)
    selected = ui.chapter_tree.selection()
    if not job or not selected or ui.parsed.encoding in ("EPUB", "MOBI", "漫画"):
        return
    node = ui.outline_nodes.get(selected[0])
    if not node or node["kind"] != "chapter":
        return
    chapter = ui.parsed.chapters[node["start"]]
    win, panel, action, show = sheet(ui, "章节改名", 450)
    name = tk.StringVar(win, chapter.title)
    entry = ttk.Entry(panel, textvariable=name)
    entry.pack(fill="x", pady=8)

    def save():
        title = name.get().strip()
        if not title or job is not _editable(ui):
            return
        win.destroy()
        if title != chapter.title:
            job.chapter_titles[str(chapter.line)] = title
            _refresh(ui, job, "章节已改名为" + title, chapter.line)

    button = action("保存", save, True)
    trace = name.trace_add(
        "write", lambda *_: button.state(["!disabled"] if name.get().strip() else ["disabled"])
    )
    win.bind(
        "<Destroy>",
        lambda e: name.trace_remove("write", trace) if e.widget is win else None,
        add="+",
    )
    action("取消", win.destroy)
    show()
    entry.focus_set()
    entry.selection_range(0, "end")


def merge_heading(ui, job, chapter, previous):
    if job is not _editable(ui) or chapter.line <= 0 or str(chapter.line) in job.supplements:
        return
    job.body_lines = sorted(set(job.body_lines + [chapter.line]))
    job.recovered = [n for n in job.recovered if n != chapter.line]
    job.chapter_titles.pop(str(chapter.line), None)
    _refresh(ui, job, "已将原文并回上一章", previous)


def menu(ui, event):
    from studio import popup, page_cover, sort_sections
    from desktop import select_cover

    job = _editable(ui)
    item = ui.chapter_tree.identify_row(event.y)
    if not job or not item or ui.parsed.encoding in ("EPUB", "MOBI"):
        return
    ui.chapter_tree.selection_set(item)
    node = ui.outline_nodes.get(item, {})
    rows = []
    if job.kind == "comic":
        if node.get("kind") == "part":
            rows.append(("分篇排序…", lambda: sort_sections(ui), "sort"))
        else:
            rows.extend(
                [
                    ("设此页为封面", lambda: select_cover(ui), "cover"),
                    ("从当前页取封面…", lambda: page_cover(ui), "picture"),
                ]
            )
    elif node.get("kind") == "chapter":
        rows.append(("章节改名…", lambda: rename_selection(ui), "edit"))
        i = node["start"]
        chapters = ui.parsed.chapters
        ch = chapters[i]
        if (
            i > 0
            and ch.line > 0
            and chapters[i - 1].kind == "chapter"
            and str(ch.line) not in job.supplements
        ):
            rows.append(("并回上一章", lambda: merge_heading(ui, job, ch, chapters[i - 1].line)))
        merged = [
            n
            for n in job.body_lines
            if n > ch.line and (i + 1 == len(chapters) or n < chapters[i + 1].line)
        ]
        if merged:

            def undo():
                job.body_lines = [n for n in job.body_lines if n not in merged]
                job.recovered = sorted(set(job.recovered + merged))
                _refresh(ui, job, "已恢复章节", merged[0])

            rows.append(("恢复并入的章节", undo))
    rows.append(("重新识别", ui.reset_chapters, "reload"))
    popup(ui.chapter_tree, rows, (event.x_root, event.y_root))
