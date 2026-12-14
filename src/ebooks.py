# SPDX-License-Identifier: AGPL-3.0-only
"""Read local, unencrypted ebooks without flattening their original spine into TXT."""

from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
import os, posixpath, shutil, subprocess, tempfile, time, zipfile, hashlib, uuid
from datetime import datetime, timezone
from html import escape

from document_worker import CANCELLED
from paths import DATA
from encoder_trust import identity, verified_encoder

BOOKS = {".epub", ".mobi"}
OP = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
MIB = 1024**2


def check_stop():
    if CANCELLED.get()():
        raise InterruptedError("已停止读取电子书")


def resolve(base, href):
    parts = urlsplit(href)
    if parts.netloc or parts.scheme:
        raise ValueError("电子书引用了外部资源")
    name = unquote(parts.path)
    result = posixpath.normpath(posixpath.join(posixpath.dirname(base), name)) if name else base
    if ":" in result or "\\" in result or result.startswith(("/", "../")) or result in (".", ".."):
        raise ValueError("电子书资源路径不合法")
    return result


def xml(z, name, limit=12 * MIB):
    if z.getinfo(name).file_size > limit:
        raise ValueError("电子书的单个文档过大")
    data = z.read(name)
    if b"<!ENTITY" in data.upper():
        raise ValueError("不支持含有自定义 XML 实体的电子书")
    return ET.fromstring(data)


def package(z):
    infos = z.infolist()
    if len(infos) > 24000 or sum(i.file_size for i in infos) > 2 * 1024 * MIB:
        raise ValueError("电子书展开后过大，请拆分后导入")
    seen = set()
    for i in infos:
        name = i.filename.rstrip("/")
        if (
            not name
            or i.flag_bits & 1
            or i.file_size > 96 * MIB
            or name in seen
            or any(p in ("..", ".", "") for p in name.split("/"))
            or "\\" in name
            or ":" in name
        ):
            raise ValueError("检测到加密、重复或不安全的电子书条目")
        seen.add(name)
    if "META-INF/encryption.xml" in seen:
        raise ValueError("此书含加密或混淆的资源，请先使用未加密版本")
    node = xml(z, "META-INF/container.xml", MIB).find(".//{*}rootfile")
    if node is None:
        raise ValueError("找不到电子书的 OPF 清单")
    opf = resolve("", node.get("full-path", ""))
    pkg = xml(z, opf)
    if any(pkg.find(OP + key) is None for key in ("manifest", "metadata", "spine")):
        raise ValueError("电子书缺少元数据、清单或阅读顺序")
    return opf, pkg


def embedded(path, dest):
    """Only accept a complete ZIP carried by an SRCS record of an unencrypted book."""
    with path.open("rb") as f:
        head = f.read(78)
        count = int.from_bytes(head[76:78], "big")
        if head[60:68] != b"BOOKMOBI" or count < 2:
            raise ValueError("无效的 MOBI 文件头")
        offsets = [int.from_bytes(f.read(8)[:4], "big") for _ in range(count)] + [
            path.stat().st_size
        ]
        if offsets[0] < 78 + count * 8 or offsets != sorted(offsets):
            raise ValueError("MOBI 记录表不完整")
        found = None
        for i, pos in enumerate(offsets[:-1]):
            check_stop()
            f.seek(pos)
            data = f.read(min(40, offsets[i + 1] - pos))
            if i == 0 and data[16:20] != b"MOBI":
                raise ValueError("不支持的 MOBI 结构")
            if data[16:20] == b"MOBI" and data[12:14] != b"\0\0":
                raise ValueError("受保护的 MOBI 无法转换，请提供未加密原书")
            if data.startswith(b"SRCS") and data[16:20] == b"PK\x03\x04":
                size = int.from_bytes(data[8:12], "big")
                if 0 < size <= min(512 * MIB, offsets[i + 1] - pos - 16):
                    found = (pos + 16, size)
        if not found:
            return False
        f.seek(found[0])
        remain = found[1]
        with dest.open("wb") as stream:
            while remain:
                check_stop()
                data = f.read(min(remain, MIB))
                if not data:
                    raise ValueError("MOBI 源包已损坏")
                stream.write(data)
                remain -= len(data)
    if not zipfile.is_zipfile(dest):
        return False
    with zipfile.ZipFile(dest) as z:
        if "META-INF/container.xml" not in z.namelist():
            return False
        opf, pkg = package(z)
        # ZBook's two-output path removed just this itemref in the encoder copy.
        return (
            opf == "OEBPS/content.opf"
            and pkg.get("version") == "3.0"
            and "OEBPS/nav.xhtml" in z.namelist()
            and "OEBPS/cover.xhtml" in z.namelist()
            and pkg.find(".//{*}item[@id='cover-page'][@href='cover.xhtml']") is not None
        )


def calibre(path, dest):
    # Never look up an executable next to the book, in the cwd or on PATH.
    tool = Path(os.environ.get("ProgramW6432", r"C:\Program Files")) / "Calibre2/ebook-convert.exe"
    if not tool.is_file():
        raise ValueError("此旧书没有可直接还原的 EPUB 3，需本机安装 Calibre 才能读取")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CALIBRE_", "PYTHON", "QT_"))}
    env.update(
        TEMP=str(dest.parent),
        TMP=str(dest.parent),
        CALIBRE_CONFIG_DIRECTORY=str(dest.parent / "profile"),
    )
    with verified_encoder(identity(tool)) as name:
        proc = subprocess.Popen(
            [
                name,
                str(path),
                str(dest),
                "--epub-version",
                "3",
                "--output-profile",
                "tablet",
                "--no-default-epub-cover",
            ],
            cwd=dest.parent,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    start = time.monotonic()
    try:
        while proc.poll() is None:
            check_stop()
            if time.monotonic() - start > 600:
                raise TimeoutError("读取旧书超时")
            time.sleep(0.12)
        if proc.returncode or not zipfile.is_zipfile(dest):
            raise ValueError("无法解析旧书，请核对源文件是否损坏或受保护")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


@contextmanager
def open_book(path, upgrade=False):
    path = Path(path)
    if path.stat().st_size > 512 * MIB:
        raise ValueError("电子书超过 512 MiB")
    with tempfile.TemporaryDirectory(prefix="ZBook-read-") as tmp:
        source = path
        embedded_book = False
        if path.suffix.lower() == ".mobi":
            source = Path(tmp) / "restore.epub"
            embedded_book = embedded(path, source)
            if not embedded_book:
                source = Path(tmp) / "converted.epub"
                calibre(path, source)
        elif upgrade:
            with zipfile.ZipFile(path) as z:
                _, pkg = package(z)
                if pkg.get("version", "").startswith("2"):
                    source = Path(tmp) / "converted.epub"
                    calibre(path, source)
        with zipfile.ZipFile(source) as z:
            opf, pkg = package(z)
            if embedded_book:
                spine = pkg.find(OP + "spine")
                if not any(el.get("idref") == "cover-page" for el in spine):
                    spine.insert(0, ET.Element(OP + "itemref", {"idref": "cover-page"}))
            yield z, opf, pkg, embedded_book


def cover_item(pkg):
    man = pkg.find(OP + "manifest")
    meta = pkg.find(".//{*}meta[@name='cover']")
    for el in man:
        if "cover-image" in el.get("properties", "").split():
            return el
    for el in man:
        if (
            meta is not None
            and el.get("id") == meta.get("content")
            and el.get("media-type", "").startswith("image/")
        ):
            return el
    return None


def opening_author(z, opf, pkg, title):
    """Only inspect short front matter when the original creator is missing."""
    from core import opening_credit

    manifest = {el.get("id"): el for el in pkg.find(OP + "manifest")}
    lines = []
    for ref in list(pkg.find(OP + "spine"))[:3]:
        check_stop()
        entry = manifest.get(ref.get("idref"))
        if entry is None or entry.get("media-type") != "application/xhtml+xml":
            continue
        name = resolve(opf, entry.get("href", ""))
        if name not in z.NameToInfo or z.getinfo(name).file_size > 512 * 1024:
            break
        body = xml(z, name).find("{*}body")
        if body is None:
            continue
        for el in body.iter():
            if el.tag.rsplit("}", 1)[-1] in ("p", "h1", "h2", "h3", "li", "address") or (
                not len(el) and el.tag.endswith("}div")
            ):
                text = "".join(el.itertext()).strip()
                if text:
                    lines.append(text[:200])
            if len(lines) >= 40:
                break
        if len(lines) >= 40:
            break
    return opening_credit(title, "\n".join(lines))


def book_job(path, *, name_mode="auto"):
    from core import BookJob

    with open_book(path) as (z, opf, pkg, restored):
        meta = pkg.find(OP + "metadata")
        title = (meta.findtext(DC + "title") or path.stem).strip()
        author = (meta.findtext(DC + "creator") or "").strip()
        if not author or author.casefold() in ("unknown", "未知", "未知作者"):
            from core import parse_metadata
            from naming import book_fields

            original = parse_metadata(path.name)
            file_title, file_author = book_fields(
                path.stem, name_mode, original.title, original.author
            )
            if not (meta.findtext(DC + "title") or "").strip():
                title = file_title
            author = opening_author(z, opf, pkg, title) or file_author
        j = BookJob(str(path), title or path.stem, author)
        if path.suffix.lower() == ".mobi":
            j.notes.append(
                "已读取内嵌 EPUB 书稿" if restored else "旧书经本机 Calibre 还原，请核对排版与目录"
            )
        el = cover_item(pkg)
        if el is not None:
            name = resolve(opf, el.get("href", ""))
            j.cover_mode = "embedded"
            j.cover_source = "原书封面"
            if name in z.NameToInfo and z.getinfo(name).file_size <= 20_000_000:
                from safe_image import open_image
                from io import BytesIO

                raw = z.read(name)
                try:
                    with open_image(BytesIO(raw)) as im:
                        im.load()
                    folder = DATA / "covers"
                    folder.mkdir(parents=True, exist_ok=True)
                    target = folder / (hashlib.sha256(raw).hexdigest() + ".img")
                    if not target.exists():
                        target.write_bytes(raw)
                    j.cover_path = str(target)
                    j.cover_source = "原书封面"
                    j.cover_mode = "embedded"
                except OSError, ValueError:
                    j.notes.append("原书封面预览失败，保留原件")
        return j


def navigation(z, opf, pkg):
    links = []
    man = pkg.find(OP + "manifest")
    nav = next((el for el in man if "nav" in el.get("properties", "").split()), None)
    if nav is not None:
        base = resolve(opf, nav.get("href"))
        tree = xml(z, base)
        table = next(
            (
                el
                for el in tree.iter()
                if "toc" in el.get("{http://www.idpf.org/2007/ops}type", "").split()
            ),
            None,
        )

        def visit(el, depth):
            if depth > 24:
                raise ValueError("目录嵌套层数过多")
            for child in el:
                if child.tag.endswith("}a") and child.get("href"):
                    href = child.get("href")
                    links.append(
                        (
                            resolve(base, href),
                            unquote(urlsplit(href).fragment),
                            "".join(child.itertext()).strip(),
                            max(depth, 1),
                        )
                    )
                else:
                    visit(child, depth + int(child.tag.endswith("}ol")))

        if table is not None:
            visit(table, 0)
    if not links:
        ncx = next((i for i in man if i.get("media-type") == "application/x-dtbncx+xml"), None)
        if ncx is not None:
            base = resolve(opf, ncx.get("href"))

            def visit_ncx(el, depth):
                if depth > 24:
                    raise ValueError("目录嵌套层数过多")
                for item in el.findall("{*}navPoint"):
                    content = item.find("{*}content")
                    if content is not None:
                        href = content.get("src", "")
                        links.append(
                            (
                                resolve(base, href),
                                unquote(urlsplit(href).fragment),
                                item.findtext("{*}navLabel/{*}text") or "",
                                depth,
                            )
                        )
                    visit_ncx(item, depth + 1)

            table = xml(z, base).find(".//{*}navMap")
            if table is not None:
                visit_ncx(table, 1)
    return links


def preview(job):
    from core import ParsedBook, Chapter, Metadata, volume_heading

    with open_book(job.path) as (z, opf, pkg, _):
        manifest = {
            el.get("id"): resolve(opf, el.get("href", ""))
            for el in pkg.find(OP + "manifest")
            if not urlsplit(el.get("href", "")).scheme
        }
        source = navigation(z, opf, pkg)
        pictures = {}
        for item in pkg.find(OP + "manifest"):
            if (
                item.get("media-type") in ("image/png", "image/jpeg", "image/webp")
                and item.get("id") in manifest
            ):
                image = manifest[item.get("id")]
                if image in z.NameToInfo and z.getinfo(image).file_size <= 20_000_000:
                    pictures[item.get("id")] = image
        links = {}
        for name, anchor, title, depth in source:
            links.setdefault(name, []).append((anchor, title, depth))
        chapters = []
        count = 0
        notes = []
        for ix, ref in enumerate(pkg.find(OP + "spine"), 1):
            check_stop()
            path = manifest[ref.get("idref")]
            root = xml(z, path)
            body = root.find("{*}body")
            if body is None:
                continue
            labels = links.get(path, [])
            marks = {frag: i for i, (frag, *_) in enumerate(labels) if frag}
            chunks = [[] for _ in labels] or [[]]
            current = 0

            def walk(el):
                nonlocal current
                if el.get("id") in marks:
                    current = marks[el.get("id")]
                # The title already has its own UI row. Skip only an identical,
                # leading heading in the preview. Keep paragraphs and the book intact.
                if (
                    labels
                    and el.tag.rsplit("}", 1)[-1] in ("h1", "h2", "h3", "h4", "h5", "h6")
                    and not "".join(chunks[current]).strip()
                    and "".join(el.itertext()).strip() == labels[current][1].strip()
                    and not any(node.tag.endswith(("}img", "}image")) for node in el.iter())
                ):
                    return
                if el.text:
                    chunks[current].append(el.text)
                if el.tag.endswith(("}img", "}image")):
                    chunks[current].append("〔插图〕")
                for ch in el:
                    walk(ch)
                    if ch.tail:
                        chunks[current].append(ch.tail)
                if el.tag.endswith(("}p", "}div", "}h1", "}h2", "}br")):
                    chunks[current].append("\n")

            walk(body)
            if not labels and chapters and source:
                extra = "".join(chunks[0]).strip()
                count += len(extra)
                if count > 16_000_000:
                    raise ValueError("电子书预览过大")
                if extra:
                    chapters[-1].text += "\n" + extra
                continue
            if not labels and source and not "".join(chunks[0]).replace("〔插图〕", "").strip():
                continue
            if not labels:
                labels = [("", root.findtext(".//{*}title") or f"第 {ix} 页", 1)]
            for (_, title, depth), part in zip(labels, chunks):
                text = "".join(part).strip()
                count += len(text)
                if count > 16_000_000:
                    raise ValueError("电子书预览过大")
                chapters.append(Chapter(title, text, len(chapters) + 1, depth))
        if any(path not in z.NameToInfo for path in links):
            notes.append("原书存在失效目录链接")
        if not chapters:
            raise ValueError("电子书中没有可预览的页面")
        for i, ch in enumerate(chapters[:-1]):
            if ch.level == 1 and chapters[i + 1].level > ch.level and volume_heading(ch.title):
                ch.kind = "volume"
        return ParsedBook(
            Metadata(job.title, job.author),
            chapters,
            Path(job.path).suffix[1:].upper(),
            count,
            notes,
            pictures=pictures,
            media_source=job.path,
            language=pkg.findtext(OP + "metadata/" + DC + "language") or "zh-CN",
        )


def repair_calibre_cover(z, opf, pkg):
    """Only collapse a generated title page and a second, image-only Calibre cover."""
    man = pkg.find(OP + "manifest")
    spine = pkg.find(OP + "spine")
    existing = cover_item(pkg)
    if len(spine) < 3 or existing is None:
        return {}, set()
    by_id = {el.get("id"): el for el in man}
    first, second = (by_id.get(x.get("idref")) for x in spine[:2])
    if (
        first is None
        or second is None
        or "calibre:title-page" not in first.get("properties", "").split()
    ):
        return {}, set()
    lead, dup = (resolve(opf, x.attrib["href"]) for x in (first, second))
    picture = resolve(opf, existing.get("href", ""))
    if (
        lead == dup
        or lead not in z.NameToInfo
        or dup not in z.NameToInfo
        or picture not in z.NameToInfo
    ):
        return {}, set()

    def cover_ref(name):
        root = xml(z, name)
        body = root.find("{*}body")
        if (
            body is None
            or "".join(body.itertext()).strip()
            or root.find(".//{*}meta[@name='calibre:cover'][@content='true']") is None
        ):
            return ""
        images = [item for item in body.iter() if item.tag.endswith(("}image", "}img"))]
        if len(images) != 1:
            return ""
        return images[0].get("{http://www.w3.org/1999/xlink}href") or images[0].get("src", "")

    src = cover_ref(dup)
    if not src or resolve(lead, cover_ref(lead)) != picture:
        return {}, set()
    if any(name == lead for name, _, _, _ in navigation(z, opf, pkg)):
        return {}, set()
    if any(resolve(opf, s.get("href", "")) == lead for s in pkg.findall(".//{*}reference")):
        return {}, set()
    replacements = {}
    if resolve(dup, src) != picture:
        if resolve(dup, src) in z.NameToInfo or posixpath.basename(src) != "calibre_cover.jpg":
            return {}, set()
        from urllib.parse import quote

        link = quote(posixpath.relpath(picture, posixpath.dirname(dup) or "."))
        raw = z.read(dup)
        token = b'"' + src.encode("utf8") + b'"'
        if raw.count(token) != 1:
            return {}, set()
        replacements[dup] = raw.replace(token, b'"' + link.encode("ascii") + b'"')
    spine.remove(spine[0])
    man.remove(first)
    return replacements, {lead}


def export(job, target, cover, style, upgrade=True):
    """Preserve all original files, including scripts-free notes, ruby, fonts and artwork."""
    from epub_export import cover_bytes

    with open_book(job.path, upgrade=upgrade) as (z, opf, pkg, restored):
        man = pkg.find(OP + "manifest")
        spine = pkg.find(OP + "spine")
        meta = pkg.find(OP + "metadata")

        def change(tag, value):
            el = meta.find(DC + tag)
            if el is None:
                if not value:
                    return
                el = ET.SubElement(meta, DC + tag)
            if (el.text or "").strip() != value:
                el.text = value

        change("title", job.title)
        change("creator", job.author)
        if pkg.get("version") == "3.0":
            modified = meta.find("{*}meta[@property='dcterms:modified']")
            if modified is None:
                modified = ET.SubElement(meta, OP + "meta", {"property": "dcterms:modified"})
            modified.text = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        existing = cover_item(pkg)
        extra, skip = repair_calibre_cover(z, opf, pkg)
        skip.update(extra)
        if (
            job.cover_mode in ("generated", "image")
            or (cover and job.cover_mode != "embedded")
            or existing is None
        ):
            if existing is not None and existing.get("media-type") in ("image/jpeg", "image/png"):
                name = resolve(opf, existing.get("href"))
                data = cover_bytes(cover, job.title, job.author, style)
                if existing.get("media-type") == "image/png":
                    from PIL import Image
                    from io import BytesIO

                    buf = BytesIO()
                    with Image.open(BytesIO(data)) as im:
                        im.save(buf, "PNG")
                    data = buf.getvalue()
                extra[name] = data
                skip.add(name)
            else:
                base = "zcover-" + uuid.uuid4().hex[:10]
                if existing is not None:
                    previous = existing.get("properties", "").split()
                    if "cover-image" in previous:
                        previous.remove("cover-image")
                    if previous:
                        existing.set("properties", " ".join(previous))
                    else:
                        existing.attrib.pop("properties", None)
                existing = ET.SubElement(
                    man,
                    OP + "item",
                    {"id": base, "href": base + ".jpg", "media-type": "image/jpeg"},
                )
                extra[resolve(opf, base + ".jpg")] = cover_bytes(
                    cover, job.title, job.author, style
                )
                ET.SubElement(
                    man,
                    OP + "item",
                    {
                        "id": base + "-page",
                        "href": base + ".xhtml",
                        "media-type": "application/xhtml+xml",
                    },
                )
                spine.insert(0, ET.Element(OP + "itemref", {"idref": base + "-page"}))
                extra[resolve(opf, base + ".xhtml")] = (
                    '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>封面</title></head><body><div><img style="max-width:100%" src="'
                    + base
                    + '.jpg" alt="'
                    + escape(job.title)
                    + '"/></div></body></html>'
                ).encode()
        if existing is not None:
            if pkg.get("version") == "3.0":
                existing.set(
                    "properties",
                    " ".join(
                        dict.fromkeys(existing.get("properties", "").split() + ["cover-image"])
                    ),
                )
            legacy = meta.find("{*}meta[@name='cover']")
            if legacy is None:
                legacy = ET.SubElement(meta, OP + "meta", {"name": "cover"})
            legacy.set("content", existing.get("id"))
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as dest:
            dest.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            for el in z.infolist():
                check_stop()
                if el.filename in skip or el.filename == "mimetype" or el.is_dir():
                    continue
                if el.filename == opf:
                    dest.writestr(opf, ET.tostring(pkg, encoding="utf-8", xml_declaration=True))
                else:
                    with z.open(el) as inp, dest.open(el.filename, "w") as out:
                        shutil.copyfileobj(inp, out, 1024 * 512)
            for name, raw in extra.items():
                dest.writestr(name, raw)
        with zipfile.ZipFile(target) as final:
            if final.testzip():
                raise ValueError("电子书资源不完整")
            for item in man:
                href = item.get("href", "")
                if not urlsplit(href).scheme and resolve(opf, href) not in final.NameToInfo:
                    raise ValueError("原书中找不到资源 " + href)
            ids = {i.get("id") for i in man}
            if any(el.get("idref") not in ids for el in spine):
                raise ValueError("原书阅读顺序引用不存在")
        return len(spine)
