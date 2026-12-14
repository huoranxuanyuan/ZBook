# SPDX-License-Identifier: AGPL-3.0-only
"""Single-page comic inputs. Zip members are decoded in memory, never extracted."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from html import escape
from io import BytesIO
from pathlib import Path, PurePosixPath
import os
import re
import uuid
import time
import zipfile

from PIL import Image, ImageOps

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
ZIP_TYPES = {".zip", ".cbz"}
ARCHIVES = ZIP_TYPES | {
    ".rar",
    ".cbr",
    ".7z",
    ".cb7",
    ".tar",
    ".cbt",
    ".tgz",
    ".tar.gz",
    ".tbz2",
    ".tar.bz2",
    ".txz",
    ".tar.xz",
}
ARCHIVE_MASK = " ".join("*" + s for s in sorted(ARCHIVES))
MAX_PAGES = 5000
MAX_BOOKS = 250
MAX_IMAGE = 48 * 1024**2
MAX_PAYLOAD = 3 * 1024**3
DEVICES = {
    "leaf5": ("文石 Leaf5+ · 1264 × 1680", (1264, 1680)),
    "kindle6": ("Kindle 6 英寸 · 1072 × 1448", (1072, 1448)),
    "paperwhite11": ("Kindle Paperwhite 6.8 英寸 · 1236 × 1648", (1236, 1648)),
    "paperwhite12": ("Kindle Paperwhite 7 英寸 · 1264 × 1680", (1264, 1680)),
    "clara": ("Kobo Clara BW · 1072 × 1448", (1072, 1448)),
    "go103": ("文石 Go 10.3 · 1860 × 2480", (1860, 2480)),
    "original": ("通用 · 原始尺寸", None),
}
DIRECTIONS = {"ltr": "从左向右", "rtl": "从右向左"}


def natural(name):
    return tuple(
        (1, int(s)) if s.isdecimal() and len(s) < 50 else (0, s.casefold())
        for s in re.split(r"(\d+)", name)
    )


def is_cache_folder(name):
    # Synology stores a miniature per file under @eaDir, including on SMB shares.
    return name.casefold() in {"@eadir", "__macosx", ".thumbnails", ".thumbs", "#recycle"}


def is_picture(name):
    p = PurePosixPath(name.replace("\\", "/"))
    return p.suffix.lower() in IMAGES and not any(
        i.startswith(".") or is_cache_folder(i) for i in p.parts
    )


def is_archive(path):
    return str(path).casefold().endswith(tuple(ARCHIVES))


def folder_entries(root, merge=False):
    """Preserve the relative section of each page, ignoring junctions and NAS caches."""
    root = Path(root)

    def visit(directory, depth):
        if depth > 48:
            raise ValueError("子目录层级超过限制")
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_symlink() or (os.name == "nt" and os.path.isjunction(entry.path)):
                    continue
                if entry.name.startswith(".") or is_cache_folder(entry.name):
                    continue
                item = Path(entry.path)
                if entry.is_file(follow_symlinks=False) and is_picture(entry.name):
                    yield item.relative_to(root).as_posix(), entry.stat()
                elif merge and entry.is_dir(follow_symlinks=False):
                    yield from visit(item, depth + 1)

    yield from visit(root, 0)


def section_of(member):
    return PurePosixPath(member.replace("\\", "/")).parent.as_posix()


def section_sort(member):
    path = PurePosixPath(member.replace("\\", "/"))
    # Sort the entire section before its first page, including decimal side stories.
    return (tuple((natural(part), part) for part in path.parent.parts), natural(path.name), member)


def _catalog_rows(path, merge_folders):
    path = Path(path)
    rows = []
    if path.is_dir():
        for member, stat in folder_entries(path, merge_folders):
            rows.append((member, stat.st_size))
            if len(rows) > MAX_PAGES:
                raise ValueError("漫画超过 5000 页，请按卷拆分")
    elif is_archive(path):
        if path.stat().st_size > MAX_PAYLOAD:
            raise ValueError("漫画包超过 3 GB，请按卷拆分")
        if path.suffix.lower() in ZIP_TYPES:
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist():
                    name = info.filename
                    if info.is_dir() or not is_picture(name):
                        continue
                    if info.flag_bits & 1:
                        raise ValueError("请先解密漫画压缩包")
                    rows.append((name, info.file_size))
                    if len(rows) > MAX_PAGES:
                        raise ValueError("漫画超过 5000 页，请按卷拆分")
        else:
            from archive_reader import scan

            rows = scan(path)
    else:
        raise ValueError("请选择漫画文件夹或支持的压缩包")
    if not rows:
        raise ValueError("没有找到支持的漫画图片")
    if len(rows) > MAX_PAGES or sum(s for _, s in rows) > MAX_PAYLOAD:
        raise ValueError("每本漫画最多 5000 页、3 GB，请按卷拆分")
    if any(s > MAX_IMAGE or s <= 0 for _, s in rows):
        raise ValueError("存在空图片或超过 48 MB 的单页")
    if len(set(n for n, _ in rows)) != len(rows):
        raise ValueError("漫画包内有同名页面，请整理后再导入")
    return sorted(rows, key=lambda r: section_sort(r[0]))


def catalog(path, merge_folders=False):
    return [name for name, _ in _catalog_rows(path, merge_folders)]


def ordered_pages(job):
    if job.sources:
        from urllib.parse import quote

        pages = []
        used = 0
        if len(job.sources) > MAX_BOOKS:
            raise ValueError("合订来源超过 250 项")
        for i, source in enumerate(job.sources):
            path = Path(source)
            if job.merge_folders:
                if not path.is_dir():
                    raise ValueError("合订文件夹已移动或不存在")
            elif not is_archive(source) or not path.is_file():
                raise ValueError("合订来源缺失或不是漫画包")
            rows = _catalog_rows(path, job.merge_folders)
            used += sum(size for _, size in rows)
            if used > MAX_PAYLOAD or len(pages) + len(rows) > MAX_PAGES:
                raise ValueError("合订超过 5000 页或 3 GiB，请拆分")
            pages.extend(f"{i}/" + quote(name, safe="") for name, _ in rows)
    else:
        pages = catalog(job.path, job.merge_folders)
    if job.section_order:
        order = {name: i for i, name in enumerate(job.section_order)}
        if set(order) != {section_of(n) for n in pages}:
            raise ValueError("分篇目录已变化，请恢复自然顺序后重新识别")
        pages.sort(key=lambda n: order[section_of(n)])
    if job.pinned_page:
        if job.pinned_page not in pages:
            raise ValueError("指定的封面已变化，请重新选择")
        job.cover_page = pages.index(job.pinned_page) + 1
    return pages


class Joined:
    """Open one section at a time, from selected folders or mixed archives."""

    def __init__(self, job, cancel):
        from contextlib import ExitStack

        self.stack = ExitStack()
        self.job = job
        self.current = None
        self.cancel = cancel

    def open(self, member):
        from urllib.parse import unquote

        index, name = member.split("/", 1)
        if not index.isdecimal() or int(index) >= len(self.job.sources):
            raise ValueError("分篇来源错误")
        if self.job.merge_folders:
            return _open_page_file(self.job.sources[int(index)], unquote(name))
        if self.current != index:
            self.stack.close()
            self.reader = self.stack.enter_context(
                source_zip(self.job.sources[int(index)], self.cancel)
            )
            self.current = index
        return self.reader.open(unquote(name))


@contextmanager
def job_reader(job, cancel=None):
    if job.sources:
        reader = Joined(job, cancel)
        with reader.stack:
            yield reader
    else:
        with source_zip(job.path, cancel) as reader:
            yield reader


def preview_job(job, member, size):
    with job_reader(job) as archive, page_image(job.path, member, archive) as im:
        im.thumbnail(size, Image.Resampling.LANCZOS)
        return im.copy()


def sections_for(job, book):
    from naming import EXT, section_name

    labels = {}
    for ix, (page, key) in enumerate(section_starts(book).items(), 1):
        name = EXT.sub("", Path(job.sources[int(key)]).name) if job.sources else key
        labels[page] = section_name(name, job.section_rule, ix)
    return labels


def read_comic(job):
    from core import Chapter, Metadata, ParsedBook

    pages = ordered_pages(job)
    warnings = []
    if not 1 <= job.cover_page <= len(pages):
        raise ValueError(f"封面页须在 1 至 {len(pages)} 之间")
    if len(pages) == 1:
        warnings.append("仅找到一张图片")
    for index, (a, b) in enumerate(zip(pages, pages[1:]), 2):
        if section_of(a) != section_of(b):
            continue
        first = PurePosixPath(a.replace("\\", "/")).stem
        second = PurePosixPath(b.replace("\\", "/")).stem
        if (
            all(re.fullmatch(r"\d{1,8}", s) for s in (first, second))
            and int(second) > int(first) + 1
        ):
            warnings.append(f"页码可能不连续，首处在第 {index} 页前")
            break
    return ParsedBook(
        Metadata(job.title, job.author),
        [Chapter(f"第 {i} 页", n, i) for i, n in enumerate(pages, 1)],
        "漫画",
        0,
        warnings,
    )


def _open_page_file(path, member):
    f = Path(path) / member
    if (
        Path(member).is_absolute()
        or Path(member).drive
        or ".." in Path(member).parts
        or not is_picture(member)
        or f.is_symlink()
        or not f.is_file()
        or not f.resolve().is_relative_to(Path(path).resolve())
    ):
        raise ValueError("漫画页面已改变，请重新识别")
    return f.open("rb")


@contextmanager
def page_image(path, member, archive=None):
    stream = archive.open(member) if archive else _open_page_file(path, member)
    with stream:
        data = stream.read(MAX_IMAGE + 1)
    if len(data) > MAX_IMAGE:
        raise ValueError("单张图片过大")
    with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP", "BMP", "GIF")) as im:
        if im.width * im.height > 40000000:
            raise ValueError("单页超过 4000 万像素")
        original = (
            data
            if im.format in ("JPEG", "PNG")
            and im.mode in ("L", "RGB")
            and im.getexif().get(274, 1) == 1
            and "transparency" not in im.info
            else None
        )
        ImageOps.exif_transpose(im, in_place=True)
        if im.mode in ("RGBA", "LA") or "transparency" in im.info:
            rgba = im.convert("RGBA")
            img = Image.new("RGB", im.size, "white")
            img.paste(rgba, mask=rgba.getchannel("A"))
            rgba.close()
        else:
            img = im.convert("RGB")
        try:
            img.encoded_original = original
            yield img
        finally:
            img.close()


def source_zip(path, cancel=None):
    if Path(path).is_dir():
        return nullcontext(None)
    if Path(path).suffix.lower() in ZIP_TYPES:
        return zipfile.ZipFile(path)
    from archive_reader import open_archive

    return open_archive(path, cancel)


def preview(path, member, size):
    with source_zip(path) as archive, page_image(path, member, archive) as im:
        im.thumbnail(size, Image.Resampling.LANCZOS)
        return im.copy()


def section_starts(book):
    sections = {}
    previous = None
    for i, ch in enumerate(book.chapters, 1):
        current = section_of(ch.text)
        if current != previous:
            sections[i] = current if current != "." else "卷首"
            previous = current
    return sections


def write_comic(job, book, target, cancel, progress):
    """Write one fixed-layout spine document per source image, in natural order."""
    from epub_export import verify_epub

    if job.direction not in DIRECTIONS or job.device not in DEVICES:
        raise ValueError("设备或翻页方向无效")
    size = DEVICES[job.device][1]
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    identifier = uuid.uuid4().urn
    title = escape(job.title)
    author = f"<dc:creator>{escape(job.author)}</dc:creator>" if job.author else ""
    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
    ]
    spine = []
    links = []
    points = []
    n = len(book.chapters)
    sections = sections_for(job, book)
    external = bool(job.cover_path and job.cover_mode == "image")
    grouped = len(sections) > 1
    canvas = size
    with (
        job_reader(job, cancel) as archive,
        zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as z,
    ):
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        if external:
            from epub_export import cover_bytes

            manifest.append(
                '<item id="cover-image" href="cover.jpg" media-type="image/jpeg" properties="cover-image"/>'
            )
            z.writestr(
                "OEBPS/cover.jpg",
                cover_bytes(job.cover_path, job.title, job.author),
                compress_type=zipfile.ZIP_STORED,
            )
        last_message = None
        for i, ch in enumerate(book.chapters, 1):
            if cancel.is_set():
                raise InterruptedError("已停止漫画转换")
            try:
                with page_image(job.path, ch.text, archive) as img:
                    before = img.size
                    if size:
                        img.thumbnail(size, Image.Resampling.LANCZOS)
                    w, h = img.size
                    if not canvas:
                        canvas = (w, h)
                    raw = (
                        img.encoded_original
                        if not size
                        or (
                            before == img.size
                            and img.encoded_original
                            and img.encoded_original.startswith(b"\xff\xd8")
                        )
                        else None
                    )
                    if raw is None:
                        data = BytesIO()
                        img.save(data, "JPEG", quality=92, subsampling=0)
                        raw = data.getvalue()
                    png = raw.startswith(b"\x89PNG")
            except (OSError, ValueError, zipfile.BadZipFile, Image.DecompressionBombError) as err:
                raise ValueError(f"第 {i} 页无法读取，请检查原图：{err}") from err
            cover = not external and i == job.cover_page
            image_id = "cover-image" if cover else f"img{i}"
            image_name = ("cover" if cover else f"p{i:05}") + (".png" if png else ".jpg")
            mime = "image/png" if png else "image/jpeg"
            page = f"p{i:05}.xhtml"
            attr = ' properties="cover-image"' if cover else ""
            manifest.extend(
                [
                    f'<item id="{image_id}" href="{image_name}" media-type="{mime}"{attr}/>',
                    f'<item id="p{i}" href="{page}" media-type="application/xhtml+xml"/>',
                ]
            )
            spine.append(f'<itemref idref="p{i}"/>')
            if not grouped or i in sections:
                label = escape(sections[i]) if grouped else f"第 {i} 页"
                order = len(points) + 1
                links.append(f'<li><a href="{page}">{label}</a></li>')
                points.append(
                    f'<navPoint id="n{order}" playOrder="{order}"><navLabel><text>{label}</text></navLabel><content src="{page}"/></navPoint>'
                )
            z.writestr("OEBPS/" + image_name, raw, compress_type=zipfile.ZIP_STORED)
            z.writestr(
                "OEBPS/" + page,
                f"""<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-CN"><head>
<title>第 {i} 页</title><meta name="viewport" content="width={w}, height={h}"/>
<style>html,body{{margin:0;padding:0;width:100%;height:100%}}img{{display:block;width:100%;height:100%;object-fit:contain}}</style>
</head><body><img src="{image_name}" alt="第 {i} 页"/></body></html>""",
            )
            if i == n or last_message is None or time.monotonic() - last_message >= 10:
                last_message = time.monotonic()
                progress(f"生成漫画 {i}/{n} 页")
        z.writestr(
            "OEBPS/content.opf",
            f"""<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="uid" version="3.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">{identifier}</dc:identifier>
<dc:title>{title}</dc:title>{author}<dc:language>zh-CN</dc:language><meta property="dcterms:modified">{stamp}</meta>
<meta property="rendition:layout">pre-paginated</meta><meta property="rendition:spread">none</meta>
<meta name="fixed-layout" content="true"/><meta name="original-resolution" content="{canvas[0]}x{canvas[1]}"/>
<meta name="book-type" content="comic"/><meta name="cover" content="cover-image"/></metadata>
<manifest>{''.join(manifest)}</manifest><spine toc="ncx" page-progression-direction="{job.direction}">{''.join(spine)}</spine>
<guide><reference type="text" title="第一页" href="p00001.xhtml"/></guide></package>""",
        )
        z.writestr(
            "OEBPS/nav.xhtml",
            f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN"><head><title>目录</title></head><body><nav epub:type="toc"><ol>{"".join(links)}</ol></nav></body></html>',
        )
        z.writestr(
            "OEBPS/toc.ncx",
            f'<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head><meta name="dtb:uid" content="{identifier}"/><meta name="dtb:depth" content="1"/><meta name="dtb:totalPageCount" content="{n}"/><meta name="dtb:maxPageNumber" content="{n}"/></head><docTitle><text>{title}</text></docTitle><navMap>{"".join(points)}</navMap></ncx>',
        )
    verify_epub(target)
    return n
