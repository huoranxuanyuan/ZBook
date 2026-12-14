# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded source discovery and shared desktop/encoder limits."""

from dataclasses import dataclass, field
from pathlib import Path
import os
from input_sources import SUPPORTED_SUFFIXES

MAX_BATCH_FILES = 50
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_BATCH_BYTES = 512 * 1024 * 1024
LIMIT_DESCRIPTION = "文档每本 64 MB · 含电子书合计 50 本 / 512 MB"


@dataclass
class SourceBatch:
    paths: list[Path] = field(default_factory=list)
    truncated: bool = False
    byte_limited: bool = False
    oversized: int = 0
    duplicates: int = 0
    scanned: int = 0
    errors: list[str] = field(default_factory=list)
    stopped: bool = False
    attempted: list[Path] = field(default_factory=list)
    rejected: bool = False


def _sources(values, cancel, errors, comics_only=False, merge_folders=False, books_only=False):
    from comics import is_cache_folder, is_picture, natural, is_archive

    def walk(path, depth=0):
        if cancel is not None and cancel.is_set():
            return
        try:
            if path.is_dir():
                if is_cache_folder(path.name):
                    return
                if merge_folders:
                    yield path.resolve()
                    return
                if depth > 48:
                    errors.append("文件夹层级过深：" + str(path))
                    return
                # Discover books, not individual image pages or sidecar files.
                children = []
                documents = []
                archives = []
                pictures = 0
                only_cover = True
                with os.scandir(path) as entries:
                    for entry in entries:
                        if cancel is not None and cancel.is_set():
                            return
                        if entry.is_symlink() or (
                            os.name == "nt" and os.path.isjunction(entry.path)
                        ):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            children.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            suffix = Path(entry.name).suffix.lower()
                            if suffix in SUPPORTED_SUFFIXES and not entry.name.startswith("~$"):
                                documents.append(Path(entry.path))
                            elif is_archive(entry.name):
                                archives.append(Path(entry.path))
                            elif is_picture(entry.name):
                                pictures += 1
                                if Path(entry.name).stem.casefold() not in {
                                    "cover",
                                    "folder",
                                    "封面",
                                }:
                                    only_cover = False
                if (
                    not books_only
                    and pictures
                    and (comics_only or (not documents and not only_cover))
                ):
                    yield path.resolve()
                items = (
                    documents if books_only else archives if comics_only else archives + documents
                )
                for item in sorted(items, key=lambda p: natural(p.name)):
                    yield item.resolve()
                for child in sorted(children, key=lambda p: natural(p.name)):
                    yield from walk(child, depth + 1)
            elif path.is_file() and (
                is_archive(path)
                or (
                    not comics_only
                    and path.suffix.lower() in SUPPORTED_SUFFIXES
                    and not path.name.startswith("~$")
                )
            ):
                yield path.resolve()
            elif depth == 0:
                errors.append("路径不存在或不支持：" + str(path))
        except OSError as exc:
            errors.append(str(path) + ": " + str(exc))

    for value in values:
        found = False
        before = len(errors)
        for item in walk(Path(value)):
            found = True
            yield item
        if not found and len(errors) == before and not (cancel and cancel.is_set()):
            errors.append("未找到可导入书籍：" + str(value))


def collect_sources(
    values,
    known=(),
    cancel=None,
    excluded=(),
    *,
    comics_only=False,
    merge_folders=False,
    books_only=False,
):
    result = SourceBatch()
    known_paths = {os.path.normcase(str(Path(path).resolve())) for path in known}
    from comics import is_archive, MAX_BOOKS

    total = 0
    novels = 0
    comics = 0
    for name in known_paths:
        path = Path(name)
        if is_archive(path) or path.is_dir():
            comics += 1
            continue
        novels += 1
        try:
            total += path.stat().st_size
        except OSError:
            pass
    seen = set(known_paths) | {os.path.normcase(str(Path(path).resolve())) for path in excluded}
    candidates = _sources(values, cancel, result.errors, comics_only, merge_folders, books_only)
    try:
        for path in candidates:
            if books_only and (path.is_dir() or is_archive(path)):
                continue
            result.scanned += 1
            if cancel is not None and cancel.is_set():
                break
            key = os.path.normcase(str(path))
            if key in seen:
                result.duplicates += 1
                continue
            seen.add(key)
            comic = is_archive(path) or path.is_dir()
            if comic:
                comics += 1
            else:
                novels += 1
            if novels > MAX_BATCH_FILES or comics > MAX_BOOKS:
                result.truncated = result.rejected = True
                result.paths.clear()
                result.errors.append(
                    "漫画每批最多 250 本" if comics > MAX_BOOKS else "小说每批最多 50 本"
                )
                break
            if comic:
                result.paths.append(path)
                continue
            try:
                size = path.stat().st_size
            except OSError as exc:
                if len(result.errors) < 8:
                    result.errors.append(path.name + ": " + str(exc))
                continue
            if size > (
                MAX_BATCH_BYTES if path.suffix.lower() in (".epub", ".mobi") else MAX_FILE_BYTES
            ):
                result.oversized += 1
                result.errors.append("超过单文件限制：" + str(path))
                continue
            if total + size > MAX_BATCH_BYTES:
                result.byte_limited = True
                result.errors.append("超过整批容量限制：" + str(path))
                continue
            result.paths.append(path)
            total += size
    finally:
        candidates.close()
    result.stopped = bool(cancel is not None and cancel.is_set())
    return result


def validate_batch(jobs):
    from comics import MAX_BOOKS

    if sum(getattr(j, "kind", "") == "comic" for j in jobs) > MAX_BOOKS:
        raise ValueError("漫画每批最多 250 本")
    jobs = [j for j in jobs if getattr(j, "kind", "") != "comic"]
    if len(jobs) > MAX_BATCH_FILES:
        raise ValueError(f"每批最多转换 {MAX_BATCH_FILES} 本，请拆分批次")
    total = 0
    for job in jobs:
        path = Path(job.path)
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > (
            MAX_BATCH_BYTES if path.suffix.lower() in (".epub", ".mobi") else MAX_FILE_BYTES
        ):
            limit = 512 if path.suffix.lower() in (".epub", ".mobi") else 64
            raise ValueError(f"{path.name} 超过单文件 {limit} MB 上限，请拆分后导入")
        total += size
    if total > MAX_BATCH_BYTES:
        raise ValueError("本批源文件合计超过 512 MB，请减少书籍数量")


def import_summary(count, batch):
    if batch.rejected:
        return "无法导入：小说最多 50 本、漫画最多 250 本，本次未导入，请减少文件或拆分文件夹"
    text = f"已导入 {count} 本"
    if batch.truncated:
        text += " · 达到每批 50 本上限，其余文件未导入"
    if batch.byte_limited:
        text += " · 已跳过超出合计 512 MB 的文件"
    if batch.oversized:
        text += f" · {batch.oversized} 个文件超过 64 MB"
    if batch.duplicates:
        text += f" · 跳过 {batch.duplicates} 个重复文件"
    if batch.stopped:
        text += " · 已停止"
    return text
