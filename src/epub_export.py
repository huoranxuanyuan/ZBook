# SPDX-License-Identifier: AGPL-3.0-only
"""EPUB 3 authoring with NCX compatibility and explicit cover metadata."""

from __future__ import annotations
from datetime import datetime, timezone
from html import escape
from io import BytesIO
from pathlib import Path
from safe_image import open_image
import re
import uuid
import zipfile
from xml.etree import ElementTree as ET
from PIL import Image, ImageOps, ImageDraw, ImageFont
from core import Chapter, ParsedBook
from cover_design import generated_cover, font
from reading_style import LINE_HEIGHT, PARAGRAPH_GAP

CSS = """body {font-size: 1em; line-height: 1.2; padding: 0; margin: 0 5pt;}
h1 {display: block; font-size: 1.2em; font-weight: bold; text-align: left; text-indent: 0; margin: 0em auto; line-height: 1.2; border: 0;}
p {display: block; font-size: 1em; text-indent: 2em; margin: 0em auto; line-height: 1.2; border: 0; overflow-wrap: break-word;}
.cover {margin: 0; text-align: center;} .cover img {max-width: 100%; max-height: 98vh;}
nav ol {list-style-type: none; padding-left: 1em;} nav li {margin: .4em 0;}
"""


def cover_bytes(path, title, author, cover_style="modern"):
    if not path:
        return generated_cover(title, author, style=cover_style)
    with open_image(path) as im:
        if im.width * im.height > 32_000_000:
            raise ValueError("封面像素过大，请先缩小图片")
        if (
            im.format == "JPEG"
            and im.mode == "RGB"
            and im.width <= 1800
            and im.height <= 2700
            and im.getexif().get(274, 1) == 1
        ):
            im.verify()
            return Path(path).read_bytes()
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA") or "transparency" in im.info:
            bg = Image.new("RGBA", im.size, "white")
            bg.alpha_composite(im.convert("RGBA"))
            im = bg.convert("RGB")
        else:
            im = im.convert("RGB")
        im.thumbnail((1800, 2700))
        out = BytesIO()
        im.save(out, "JPEG", quality=92)
        return out.getvalue()


def xhtml(title, body):
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN" lang="zh-CN">
<head><title>{escape(title)}</title><meta charset="utf-8"/><link href="style.css" rel="stylesheet" type="text/css"/></head>
<body>{body}</body></html>"""


def _pages(chapters):
    """Keep one TOC target per logical chapter, independent of XHTML size."""
    pages = []
    for ch in chapters:
        current = []
        size = 0
        first = True
        for line in ch.text.split("\n"):
            # A split inside an unbroken paragraph must not introduce an indent.
            offset = 0
            while True:
                chunk = line[offset : offset + 65000]
                length = len(escape(chunk).encode("utf8"))
                if len(line) - offset <= 65000 and size + length < 248000:
                    current.append(chunk)
                    size += length + 24
                    break
                if current:
                    pages.append(
                        Chapter(
                            ch.title,
                            "\n".join(current),
                            ch.line,
                            ch.level,
                            ch.kind if first else "continuation",
                        )
                    )
                    first = False
                    current = []
                    size = 0
                    continue
                cut = min(len(chunk), 40000)
                pages.append(
                    Chapter(
                        ch.title,
                        chunk[:cut],
                        ch.line,
                        ch.level,
                        ch.kind if first else "continuation",
                    )
                )
                pages[-1].inside = True
                first = False
                offset += cut
        pages.append(
            Chapter(
                ch.title,
                "\n".join(current),
                ch.line,
                ch.level,
                ch.kind if first else "continuation",
            )
        )
    return pages


def _toc_tree(pages):
    roots = []
    stack = []
    for index, ch in enumerate(pages):
        if ch.kind == "continuation":
            continue
        while stack and stack[-1][0] >= ch.level:
            stack.pop()
        node = {"title": ch.title, "href": f"chapter{index+1:05}.xhtml", "children": []}
        (stack[-1][1]["children"] if stack else roots).append(node)
        stack.append((ch.level, node))
    return roots


def _illustrations(book):
    files = {}
    if not book.pictures:
        return files
    with zipfile.ZipFile(book.media_source) as source:
        for n, name in enumerate(dict.fromkeys(book.pictures.values()), 1):
            if source.getinfo(name).file_size > 32 * 1024**2:
                raise ValueError("插图超出限制")
            with Image.open(BytesIO(source.read(name))) as pic:
                if pic.width * pic.height > 40_000_000:
                    raise ValueError("Word 插图像素过大")
                direct = (
                    pic.format in ("JPEG", "PNG", "GIF")
                    and pic.mode != "CMYK"
                    and pic.getexif().get(274, 1) == 1
                )
                ext = (
                    {"JPEG": "jpg", "PNG": "png", "GIF": "gif"}.get(pic.format) if direct else "png"
                )
                pic.load()
            files[name] = (f"figure{n}.{ext}", direct)
    return files


def _put_images(book, files, z):
    if not files:
        return
    with zipfile.ZipFile(book.media_source) as source:
        for name, (filename, direct) in files.items():
            raw = source.read(name)
            if not direct:
                with Image.open(BytesIO(raw)) as im:
                    buf = BytesIO()
                    ImageOps.exif_transpose(im).convert("RGBA").save(buf, "PNG")
                    raw = buf.getvalue()
            z.writestr("OEBPS/" + filename, raw, compress_type=zipfile.ZIP_STORED)


def _paragraphs(book, chapter, files, continued):
    out = []
    for i, line in enumerate(chapter.text.split("\n")):
        if line in book.pictures:
            path = files[book.pictures[line]][0]
            out.append(f'<div class="figure"><img src="{path}" alt="插图"/></div>')
        elif line.strip():
            attr = ' style="text-indent:0"' if i == 0 and continued else ""
            out.append(
                "<p"
                + attr
                + ">"
                + escape(line.lstrip("　") if line.startswith("　　") else line)
                + "</p>"
            )
        elif (
            out
            and out[-1] != '<div class="space"></div>'
            and book.encoding not in ("Word DOCX", "PDF 文字")
        ):
            out.append('<div class="space"></div>')
    return "".join(out)


def write_epub(
    book: ParsedBook,
    target,
    cover_path="",
    line_height=LINE_HEIGHT,
    paragraph_gap=PARAGRAPH_GAP,
    cover_style="modern",
):
    if not 0.9 <= float(line_height) <= 3 or not 0 <= float(paragraph_gap) <= 3:
        raise ValueError("行距或段距超出允许范围")
    target = Path(target)
    language = book.language
    files = _illustrations(book)

    def page_html(title, body):
        return xhtml(title, body).replace('lang="zh-CN"', f'lang="{language}"', 2)

    pages = _pages(book.chapters)
    toc = _toc_tree(pages)
    start_index = next((i for i, ch in enumerate(pages, 1) if ch.kind == "chapter"), 1)
    start_href = f"chapter{start_index:05}.xhtml"
    identifier = "urn:uuid:" + str(uuid.uuid4())
    title, author = book.metadata.title, book.metadata.author
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    image = cover_bytes(cover_path, title, author, cover_style)
    items = [
        '<item id="style" href="style.css" media-type="text/css"/>',
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '<item id="cover-image" href="cover.jpg" media-type="image/jpeg" properties="cover-image"/>',
        '<item id="cover-page" href="cover.xhtml" media-type="application/xhtml+xml"/>',
    ]
    for n, (name, _) in enumerate(files.values()):
        mime = "jpeg" if name.endswith(".jpg") else name.rsplit(".", 1)[1]
        items.append(f'<item id="fig{n}" href="{name}" media-type="image/{mime}"/>')
    spine = ['<itemref idref="cover-page"/>']
    for i in range(1, len(pages) + 1):
        items.append(
            f'<item id="ch{i}" href="chapter{i:05}.xhtml" media-type="application/xhtml+xml"/>'
        )
        spine.append(f'<itemref idref="ch{i}"/>')
    creator = f'<dc:creator id="author">{escape(author)}</dc:creator>' if author else ""
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="book-id" version="3.0" xml:lang="{language}">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="book-id">{identifier}</dc:identifier><dc:title>{escape(title)}</dc:title>{creator}
<dc:language>{language}</dc:language><meta property="dcterms:modified">{modified}</meta>
<meta name="cover" content="cover-image"/></metadata>
<manifest>{''.join(items)}</manifest><spine toc="ncx">{''.join(spine)}</spine>
<guide><reference type="cover" title="封面" href="cover.xhtml"/><reference type="text" title="正文" href="{start_href}"/></guide>
</package>"""

    def nav_nodes(nodes):
        return (
            "<ol>"
            + "".join(
                '<li><a href="'
                + n["href"]
                + '">'
                + escape(n["title"])
                + "</a>"
                + (nav_nodes(n["children"]) if n["children"] else "")
                + "</li>"
                for n in nodes
            )
            + "</ol>"
        )

    play_order = 0

    def ncx_nodes(nodes):
        nonlocal play_order
        out = []
        for n in nodes:
            play_order += 1
            num = play_order
            out.append(
                f'<navPoint id="point{num}" playOrder="{num}"><navLabel><text>{escape(n["title"])}</text></navLabel><content src="{n["href"]}"/>{ncx_nodes(n["children"])}</navPoint>'
            )
        return "".join(out)

    ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head>
<meta name="dtb:uid" content="{identifier}"/><meta name="dtb:depth" content="{max((ch.level for ch in pages),default=1)}"/><meta name="dtb:totalPageCount" content="0"/><meta name="dtb:maxPageNumber" content="0"/>
</head><docTitle><text>{escape(title)}</text></docTitle><navMap>{ncx_nodes(toc)}</navMap></ncx>"""
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        z.writestr("OEBPS/content.opf", opf)
        css = re.sub(
            r"(?m)^(body|p) \{[^}]*\}",
            lambda match: (
                match.group(0)
                .replace("line-height: 1.2;", f"line-height: {float(line_height):g};")
                .replace("margin: 0em auto;", f"margin: {float(paragraph_gap):g}em auto;")
                if match.group(1) == "p"
                else match.group(0).replace(
                    "line-height: 1.2;", f"line-height: {float(line_height):g};"
                )
            ),
            CSS,
        )
        _put_images(book, files, z)
        z.writestr(
            "OEBPS/style.css",
            css
            + "\n.figure{text-align:center}.figure img{max-width:100%;max-height:98vh}.space{height:0.7em}",
        )
        z.writestr("OEBPS/cover.jpg", image)
        z.writestr(
            "OEBPS/cover.xhtml",
            page_html(
                "封面",
                '<div class="cover"><img src="cover.jpg" alt="'
                + escape(title, quote=True)
                + '"/></div>',
            ),
        )
        z.writestr(
            "OEBPS/nav.xhtml",
            page_html(
                "目录",
                '<nav epub:type="toc" id="toc"><h1>目录</h1>'
                + nav_nodes(toc)
                + '</nav><nav epub:type="landmarks" hidden="hidden"><ol><li><a epub:type="bodymatter" href="'
                + start_href
                + '">正文</a></li></ol></nav>',
            ),
        )
        z.writestr("OEBPS/toc.ncx", ncx)
        for i, chapter in enumerate(pages, 1):
            paragraphs = _paragraphs(
                book, chapter, files, i > 1 and getattr(pages[i - 2], "inside", False)
            )
            head = (
                "" if chapter.kind == "continuation" else "<h1>" + escape(chapter.title) + "</h1>"
            )
            z.writestr(f"OEBPS/chapter{i:05}.xhtml", page_html(chapter.title, head + paragraphs))
    verify_epub(target)
    return len(pages)


def verify_epub(path):
    with zipfile.ZipFile(path) as z:
        if z.testzip():
            raise ValueError("EPUB 压缩包校验失败")
        first = z.infolist()[0]
        if (
            first.filename != "mimetype"
            or first.compress_type != zipfile.ZIP_STORED
            or z.read("mimetype") != b"application/epub+zip"
        ):
            raise ValueError("EPUB 类型标记错误")
        for name in z.namelist():
            if name.endswith((".xml", ".opf", ".ncx", ".xhtml")):
                ET.fromstring(z.read(name))
        opf = ET.fromstring(z.read("OEBPS/content.opf"))
        ns = {"o": "http://www.idpf.org/2007/opf"}
        names = set(z.namelist())
        items = {el.attrib["id"]: el.attrib["href"] for el in opf.findall("o:manifest/o:item", ns)}
        for href in items.values():
            if "OEBPS/" + href not in names:
                raise ValueError("缺少资源 " + href)
        for ref in opf.findall("o:spine/o:itemref", ns):
            if ref.get("idref") not in items:
                raise ValueError("EPUB 阅读顺序错误")
        covers = [
            el.get("id")
            for el in opf.findall("o:manifest/o:item", ns)
            if el.get("properties") == "cover-image"
        ]
        if (
            len(covers) != 1
            or opf.find("o:metadata/o:meta[@name='cover']", ns).get("content") != covers[0]
        ):
            raise ValueError("EPUB 封面声明不一致")
        for filename in ("nav.xhtml", "toc.ncx"):
            for node in ET.fromstring(z.read("OEBPS/" + filename)).iter():
                ref = node.get("href") or node.get("src")
                if ref and "OEBPS/" + ref.split("#")[0] not in names:
                    raise ValueError("目录链接失效 " + ref)
