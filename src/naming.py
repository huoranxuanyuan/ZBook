# SPDX-License-Identifier: AGPL-3.0-only
"""Independent book, comic and section naming preferences. Never rename sources."""

from pathlib import Path
import re

BOOK_NAMES = {
    "auto": "自动识别",
    "title": "文件名作书名",
    "title_author": "书名 - 作者",
    "author_title": "作者 - 书名",
}
COMIC_NAMES = {
    "auto": "去编号，保留作者与标签",
    "clean": "仅作品名，作者单独提取",
    "raw": "保留原文件名",
}
SECTION_NAMES = {"clean": "去除前置括号与编号", "raw": "保留原目录名", "number": "按顺序显示第几篇"}
LEADING = re.compile(r"^\s*(?:\d{4,}\s*[-_－]\s*)?")
EVENT = re.compile(r"^(?:\s*[\(（][^()（）]{1,80}[\)）]\s*)+")
AUTHOR = re.compile(r"^[\[【［]([^\]】］]+)[\]】］]\s*")
EXT = re.compile(r"(?i)(?:\.tar\.(?:gz|xz|bz2)|\.(?:zip|7z|rar|cb[z7rt]|tar|tgz|tbz2|txz))$")


def comic_name(name, mode="auto"):
    original = name.strip()
    cleaned = EVENT.sub("", LEADING.sub("", original)).strip()
    creator = AUTHOR.match(cleaned)
    author = creator[1].strip() if creator else ""
    member = re.search(r"[（(]([^()（）]+)[）)]$", author)
    if member:
        author = member[1].strip()
    if mode == "raw":
        return original, author
    if mode == "clean":
        cleaned = AUTHOR.sub("", cleaned)
        cleaned = re.sub(r"(?:\s*[\[【［][^\]】］]+[\]】］])+\s*$", "", cleaned).strip()
    return cleaned or original, author


def section_name(name, mode="clean", index=1):
    if mode == "number":
        return f"第 {index} 篇"
    if mode == "raw":
        return name
    return EVENT.sub("", LEADING.sub("", name)).strip() or name


def book_fields(stem, mode, title, author):
    """A filename pattern can supply a missing credit, never erase an existing one."""
    stem = stem.strip()
    if mode == "title":
        return stem, author
    if mode in ("title_author", "author_title"):
        parts = re.split(r"\s*[-－—–]\s*", stem, maxsplit=1)
        if len(parts) == 2 and all(parts):
            return (parts[0], parts[1]) if mode == "title_author" else (parts[1], parts[0])
        return stem, author
    return title, author


def apply_name(job, mode, *, refresh=False):
    p = Path(job.path)
    if job.kind == "comic":
        source = p.parent.name if job.sources else (p.name if p.is_dir() else EXT.sub("", p.name))
        job.title, job.author = comic_name(source, mode)
        return
    from core import new_job
    from ebooks import BOOKS

    ebook = p.suffix.lower() in BOOKS
    if mode == "auto" or ebook or (refresh and not job.author):
        original = new_job(job.path, encoding=job.encoding, name_mode=mode)
        title, author = original.title, original.author
        if job.author_source != "manual" and author:
            job.author_source = original.author_source
    else:
        title, author = book_fields(p.stem, mode, job.title, job.author)
        if job.author and job.author_source in ("book", "explicit"):
            author = job.author
    job.title = title
    if author and job.author_source != "manual":
        job.author = author
    if job.author:
        job.notes = [note for note in job.notes if "未识别作者" not in note]


def join_archives(paths):
    return join_comics(paths, folders=False)


def join_comics(paths, *, folders):
    from core import new_job
    from comics import natural, is_archive, MAX_BOOKS

    names = sorted(
        dict.fromkeys(str(Path(p).resolve()) for p in paths), key=lambda n: natural(Path(n).name)
    )
    if not names or len(names) > MAX_BOOKS:
        raise ValueError("合订时请选择 1 至 250 个来源")
    if folders:
        selected = {Path(name) for name in names}
        if any(not p.is_dir() or any(parent in selected for parent in p.parents) for p in selected):
            raise ValueError("请选择不同的漫画文件夹，不要同时选择父目录和子目录")
    elif not all(is_archive(n) for n in names):
        raise ValueError("请仅选择要合订的漫画压缩包")
    job = new_job(names[0])
    job.merge_folders = folders
    if len(names) > 1:
        job.sources = names
        apply_name(job, "auto")
    return job
