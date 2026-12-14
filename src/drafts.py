# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit local conversion drafts. No background library or automatic network access."""

import json
import os
import hashlib
from pathlib import Path
from tkinter import filedialog, messagebox
import uuid
from core import BookJob
from comics import DEVICES, DIRECTIONS, is_archive, MAX_BOOKS
from batch_limits import MAX_BATCH_FILES, validate_batch
from input_sources import SUPPORTED_SUFFIXES


def stamp(path, merge=False):
    try:
        path = Path(path)
        stat = path.stat()
        if path.is_dir():
            from comics import folder_entries

            digest = hashlib.sha256()
            for name, s in sorted(folder_entries(path, merge), key=lambda row: Path(row[0])):
                digest.update(repr((name, s.st_size, s.st_mtime_ns)).encode("utf-8"))
            return [digest.hexdigest()]
        return [stat.st_size, stat.st_mtime_ns]
    except OSError:
        return None


def job_stamp(job):
    if job.merge_folders and job.sources:
        return [stamp(p, True) for p in job.sources]
    return stamp(job.path, job.merge_folders)


def save(ui):
    if ui.busy or not ui.jobs:
        return
    if ui.current and not ui.save_fields():
        return
    dest = filedialog.asksaveasfilename(
        parent=ui.root,
        title="保存本地转换批次",
        defaultextension=".zbook",
        filetypes=[("ZBook 批次", "*.zbook")],
    )
    if not dest:
        return
    target = Path(dest)
    if target.suffix.lower() != ".zbook":
        messagebox.showerror("无法保存", "请选择 .zbook 批次文件", parent=ui.root)
        return
    try:
        rows = [
            {
                "job": j.to_dict(),
                "source": job_stamp(j),
                "pending": list(ui.failed_formats.get(j.id, ())),
            }
            for j in ui.jobs
        ]
        record = {
            "version": 1,
            "books": rows,
            "formats": ui.format_choice.get(),
            "output": ui.output.get(),
        }
        tmp = target.with_name(uuid.uuid4().hex + ".pending")
        tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)
        ui.status.set(f"已保存 {len(rows)} 本书的整理进度 · {target.name}")
    except OSError as exc:
        messagebox.showerror("保存失败", str(exc), parent=ui.root)


def load(ui):
    if ui.busy:
        return
    name = filedialog.askopenfilename(
        parent=ui.root, title="打开本地转换批次", filetypes=[("ZBook 批次", "*.zbook")]
    )
    if not name:
        return
    try:
        file = Path(name)
        if file.stat().st_size > 16 * 1024**2:
            raise ValueError("批次文件过大")
        data = json.loads(file.read_text(encoding="utf-8"))
        if (
            data["version"] != 1
            or not isinstance(data["books"], list)
            or not 1 <= len(data["books"]) <= MAX_BOOKS + MAX_BATCH_FILES
        ):
            raise ValueError("批次格式或数量无效")
        jobs = []
        errors = []
        failed = {}
        known = {os.path.normcase(j.path) for j in ui.jobs}
        for row in data["books"]:
            j = BookJob.from_dict(row["job"])
            if not all(
                isinstance(getattr(j, key), str)
                for key in (
                    "path",
                    "title",
                    "author",
                    "custom_regex",
                    "rule",
                    "encoding",
                    "cover_path",
                    "cover_source",
                    "cover_mode",
                )
            ):
                raise ValueError("批次字段无效")
            if not isinstance(j.chapter_titles, dict) or not all(
                isinstance(v, str) for v in j.chapter_titles.values()
            ):
                raise ValueError("章节记录无效")
            if not isinstance(j.notes, list) or not all(isinstance(v, str) for v in j.notes):
                raise ValueError("识别提示无效")
            if (
                j.kind not in ("novel", "comic")
                or j.author_source not in ("", "book", "explicit", "manual")
                or type(j.merge_folders) is not bool
                or j.device not in DEVICES
                or j.direction not in DIRECTIONS
                or type(j.cover_page) != int
                or j.cover_page < 1
                or not j.title.strip()
            ):
                raise ValueError("书籍参数无效")
            from naming import SECTION_NAMES

            if (
                not isinstance(j.sources, list)
                or len(j.sources) > MAX_BOOKS
                or (j.sources and (j.kind != "comic" or j.sources[0] != j.path))
                or not all(
                    isinstance(n, str)
                    and Path(n).is_absolute()
                    and (
                        Path(n).is_dir() if j.merge_folders else is_archive(n) and Path(n).is_file()
                    )
                    for n in j.sources
                )
                or not isinstance(j.section_order, list)
                or not all(isinstance(n, str) for n in j.section_order)
                or j.section_rule not in SECTION_NAMES
                or not isinstance(j.pinned_page, str)
                or not isinstance(j.body_lines, list)
                or not all(type(n) == int and n > 0 for n in j.body_lines)
                or not isinstance(j.recovered, list)
                or not all(type(n) == int and n > 0 for n in j.recovered)
                or not isinstance(j.supplements, dict)
                or not all(
                    key.isdecimal()
                    and isinstance(items, list)
                    and all(
                        isinstance(pair, list)
                        and len(pair) == 2
                        and all(isinstance(s, str) for s in pair)
                        for pair in items
                    )
                    for key, items in j.supplements.items()
                )
            ):
                raise ValueError("分篇或补章记录无效")
            p = Path(j.path)
            if (
                not p.is_absolute()
                or not (
                    (p.is_dir() or is_archive(p))
                    if j.kind == "comic"
                    else p.suffix.lower() in SUPPORTED_SUFFIXES
                )
                or not p.exists()
            ):
                errors.append("原文件缺失或不支持：" + p.name)
                continue
            key = os.path.normcase(str(p.resolve()))
            if key in known:
                continue
            known.add(key)
            j.id = uuid.uuid4().hex
            j.selected = bool(j.selected)
            j.chapter_count = 0
            j.preview_patterns = None
            if not row["source"] or job_stamp(j) != row["source"]:
                j.notes.append("原文件已变化，已重新识别并清除旧章名和页码定位")
                j.chapter_titles = {}
                j.cover_page = 1
                j.section_order = []
                j.pinned_page = ""
                j.recovered = []
                j.body_lines = []
                j.supplements = {}
                j.selected = True
            elif row.get("pending"):
                failed[j.id] = tuple(x for x in ("epub", "mobi") if x in row["pending"])
            if j.cover_path and not Path(j.cover_path).is_file():
                j.cover_path = ""
                j.notes.append("原封面已失效，请重新选择")
            jobs.append(j)
        validate_batch(ui.jobs + jobs)
        if not ui.jobs and jobs:
            fmt = data.get("formats")
            if fmt in ("EPUB", "MOBI", "EPUB + MOBI"):
                if fmt == "EPUB + MOBI":
                    fmt = "EPUB"
                ui.format_choice.set(fmt)
                ui.epub.set("EPUB" in fmt)
                ui.mobi.set("MOBI" in fmt)
            out = data.get("output")
            if isinstance(out, str) and Path(out).is_absolute() and Path(out).is_dir():
                ui.output.set(out)
        ui.import_issues = errors
        ui.failed_formats.update(failed)
        for j in jobs:
            ui.jobs.append(j)
            ui.prepare_job(j, refresh=False)
        ui.refresh_queue()
        if jobs:
            ui.tree.selection_set(jobs[0].id)
            ui.on_select()
        ui.status.set(f"已恢复 {len(jobs)} 本 · 跳过 {len(data['books'])-len(jobs)} 本")
        if errors:
            ui.show_quality()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        messagebox.showerror("无法打开批次", str(exc), parent=ui.root)


def retry(ui):
    if ui.busy:
        return
    if not any(j.id in ui.failed_formats for j in ui.jobs):
        ui.status.set("当前没有需要重试的失败任务")
        return
    for j in ui.jobs:
        j.selected = bool(ui.failed_formats.get(j.id))
    ui.refresh_queue()
    ui.start(retry=True)
