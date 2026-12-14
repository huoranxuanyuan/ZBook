# SPDX-License-Identifier: AGPL-3.0-only
"""Public catalog artwork, or an explicit public gallery URL. No session cookies."""

import re
import hashlib
import zipfile
from io import BytesIO
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree as ET
from safe_image import open_image, NETWORK_FORMATS
from cover_limits import ThreadPoolExecutor
import cover_limits
from urllib.parse import urlsplit
from covers import CACHE, norm, _cache_row, Cover
from naming import comic_name
import safe_network
import eh_search
from eh_search import GALLERY, LookupFailure as CoverLookupError


def _title_key(value):
    """Normalize search labels only, keeping all original metadata unchanged."""
    import ctypes
    import unicodedata

    text = unicodedata.normalize("NFKC", value)
    if hasattr(ctypes, "windll") and re.search(r"[\u3400-\u9fff]", text):
        buf = ctypes.create_unicode_buffer(len(text) * 2 + 2)
        if ctypes.windll.kernel32.LCMapStringEx(
            "zh-CN", 0x02000000, text, -1, buf, len(buf), None, None, 0
        ):
            text = buf.value
    return norm(text)


def _transposed(wanted, label):
    # Show titles with a single swapped character pair for confirmation only.
    if len(wanted) < 5 or len(wanted) != len(label) or not re.search(r"[\u3400-\u9fff]", wanted):
        return False
    for i, (a, b) in enumerate(zip(wanted, label)):
        if a != b:
            return (
                i + 1 < len(wanted)
                and not (a.isdigit() or b.isdigit())
                and wanted[i : i + 2] == label[i : i + 2][::-1]
                and wanted[i + 2 :] == label[i + 2 :]
            )
    return False


def search_md(q):
    params = {
        "title": q,
        "limit": 10,
        "order[relevance]": "desc",
        "includes[]": ["cover_art", "author"],
        "contentRating[]": ["safe"],
    }
    data = safe_network.get("https://api.mangadex.org/manga", params=params, budget=10).json()
    for item in data.get("data", []):
        attr = item["attributes"]
        titles = [*attr.get("title", {}).values()]
        for t in attr.get("altTitles", []):
            titles.extend(t.values())
        rel = item.get("relationships", [])
        cover = next(
            (x.get("attributes", {}).get("fileName") for x in rel if x["type"] == "cover_art"), None
        )
        creator = " ".join(
            x.get("attributes", {}).get("name", "") for x in rel if x["type"] == "author"
        )
        if cover and re.fullmatch(r"[\w.-]+", cover) and re.fullmatch(r"[\da-f-]+", item["id"]):
            yield titles, creator, "https://uploads.mangadex.org/covers/" + item[
                "id"
            ] + "/" + cover, "MangaDex", "https://mangadex.org/"


def search_jikan(q):
    data = safe_network.get(
        "https://api.jikan.moe/v4/manga", params={"q": q, "limit": 6, "sfw": "true"}, budget=10
    ).json()
    for item in data.get("data", []):
        titles = [x.get("title", "") for x in item.get("titles", [])]
        creator = " ".join(x.get("name", "") for x in item.get("authors", []))
        url = item.get("images", {}).get("jpg", {}).get("large_image_url")
        if url:
            yield titles, creator, url, "Jikan", "https://myanimelist.net/"


def search_bgm(q):
    data = safe_network.get(
        "https://api.bgm.tv/v0/search/subjects",
        params={"limit": 6},
        book_query=q,
        budget=9,
        headers={
            "User-Agent": "huoranxuanyuan/ZBook/1.0.1 (https://github.com/huoranxuanyuan/ZBook)"
        },
    ).json()
    for item in data.get("data", []):
        if item.get("type") != 1 or item.get("nsfw"):
            continue
        images = item.get("images") or {}
        url = images.get("large") or images.get("common")
        if url and urlsplit(url).hostname in {"lain.bgm.tv", "lain.bangumi.tv"}:
            yield [
                item.get("name", ""),
                item.get("name_cn", ""),
            ], "", url, "Bangumi", "https://bgm.tv/"


LIMITS = {".ehviewer": 256 * 1024, ".thumb": 4 * 1024 * 1024, "comicinfo.xml": 512 * 1024}


def gallery_id(data):
    fields = data.splitlines()[:4]
    offset = 2 if fields and fields[0] == b"VERSION2" else 1
    if len(fields) < offset + 2 or not re.fullmatch(rb"[0-9a-fA-F]{1,8}", fields[offset - 1]):
        return None
    gid, token = fields[offset : offset + 2]
    if re.fullmatch(rb"[1-9]\d{0,11}", gid) and re.fullmatch(rb"[a-fA-F0-9]{10}", token):
        return int(gid), token.decode("ascii")


def sidecars(job, pages):
    """Only consider the book root or the single wrapping directory of an archive."""
    from comics import ZIP_TYPES

    path = Path(job.path)
    if job.sources:
        return {}
    if path.is_dir():
        data = {}
        for name, limit in LIMITS.items():
            p = path / name
            if not p.is_file() or p.is_symlink() or p.stat().st_size > limit:
                continue
            with p.open("rb") as f:
                data[name] = f.read(limit + 1)
        return data
    parents = {page.replace("\\", "/").rpartition("/")[0] for page in pages}
    limits = dict(LIMITS)
    if len(parents) == 1 and (root := parents.pop()) and ".." not in root.split("/"):
        limits.update({root.casefold() + "/" + name: limit for name, limit in LIMITS.items()})
    files = {}
    if path.suffix.casefold() in ZIP_TYPES:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                key = info.filename.replace("\\", "/").casefold()
                limit = limits.pop(key, 0)
                if not 0 < info.file_size <= limit or info.flag_bits & 1:
                    continue
                with z.open(info) as f:
                    files[key] = f.read(limit + 1)
    else:
        from archive_reader import cover_files

        for name, raw in cover_files(path, limits):
            files[name.replace("\\", "/").casefold()] = raw
    return {
        key.rsplit("/", 1)[-1]: files.get(key.rsplit("/", 1)[-1], raw) for key, raw in files.items()
    }


def source_info(data):
    pair = gallery_id(data.get(".ehviewer", b""))
    front = None
    try:
        xml = data.get("comicinfo.xml", b"").decode("utf-8-sig")
        if xml and "<!DOCTYPE" not in xml and "<!ENTITY" not in xml:
            doc = ET.fromstring(xml)
            link = GALLERY.fullmatch((doc.findtext("Web") or "").strip())
            if not pair and link:
                pair = int(link[1]), link[2]
            item = doc.find("./Pages/Page[@Type='FrontCover']")
            if item is not None and re.fullmatch(r"\d{1,5}", item.get("Image", "")):
                front = int(item.get("Image"))
    except ValueError, ET.ParseError:
        pass
    return pair, front


def cached_art(raw, title, provider):
    with open_image(BytesIO(raw), formats=NETWORK_FORMATS) as im:
        im.load()
        ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[im.format]
        path = CACHE / (hashlib.sha256(raw).hexdigest() + ext)
        if not path.exists():
            path.write_bytes(raw)
        return Cover(str(path), title, "", "", im.width, im.height, provider, "", "本地封面", 4)


def gallery_art(pair, title):
    reply = safe_network.get(
        "https://api.e-hentai.org/api.php", gallery=list(pair), budget=10, max_bytes=1024 * 1024
    ).json()
    item = next(iter(reply.get("gmetadata", [])), {})
    thumb = item.get("thumb", "")
    if str(item.get("gid")) != str(pair[0]) or not thumb or urlsplit(thumb).scheme != "https":
        raise CoverLookupError("该画廊没有公开封面")
    return _cache_row(
        dict(
            label=item.get("title_jpn") or item.get("title") or title,
            provider="EH",
            url=thumb,
            source="https://e-hentai.org/",
            match="画廊匹配",
            allow_wide=True,
            score=4,
        )
    )


def local_art(job, pages, data, front):
    from comics import preview_job

    if front is not None and front < len(pages) and not job.section_order:
        with preview_job(job, pages[front], (480, 680)) as preview:
            raw = BytesIO()
            preview.save(raw, "PNG")
        row = cached_art(raw.getvalue(), f"第 {front+1} 页", "ComicInfo")
        row.page = front + 1
        return row
    if data.get(".thumb"):
        return cached_art(data[".thumb"], job.title, "EhViewer")


def same_first_page(job, pages, row):
    """Use the original page instead of embedding a scaled copy of the same cover."""
    from comics import preview_job
    from PIL import ImageChops, ImageStat

    if not pages or row.page:
        return False
    with preview_job(job, pages[0], (640, 900)) as page, open_image(row.path) as im:
        if abs(page.width / page.height - im.width / im.height) > 0.035:
            return False
        a, b = (img.convert("RGB").resize((32, 48)) for img in (page, im))
        return max(ImageStat.Stat(ImageChops.difference(a, b)).mean) < 7


def _eh_covers(gid, work, author, job, pages, *, online=False):
    rows = (
        cover_limits.memo(
            ("EH", gid, work, author), lambda: eh_search.search(gid, work, author, title_only=True)
        )
        if online
        else eh_search.search(gid, work, author)
    )
    if not rows:
        return []
    result = []

    def download(row):
        saved = cover_limits.memo(("thumbnail", row["url"]), lambda: _cache_row(row))
        if saved:
            return replace(saved, label=row["label"], match=row["match"], score=row["score"])

    with ThreadPoolExecutor(max_workers=1) as pool:
        for future in [pool.submit(download, row) for row in rows]:
            try:
                row = future.result()
                if not row or any(other.path == row.path for other in result):
                    continue
            except Exception:
                continue
            if job and pages:
                try:
                    if same_first_page(job, pages, row):
                        row.page = 1
                except OSError, ValueError, KeyError:
                    pass
            result.append(row)
    if not result:
        raise CoverLookupError("已找到 EH 画廊，封面下载失败，请检查网络或系统代理")
    # A translated edition or another volume can have the same artist and title.
    for item in result:
        if online and item.width >= item.height:
            item.score = 0
            item.match = "横版首图" if item.page else "横版图片"
        elif item.page == 1:
            item.score = 6
            item.match = "与首图一致"
        elif job and (
            (online and (item.score < 3 or different_edition(job.title, item.label)))
            or (not online and item.score < 5 and pages)
        ):
            item.score = min(item.score, 2)
            item.match = "请核对版本"
    result.sort(key=lambda item: -item.score)
    if (
        len(rows) > 1
        and rows[0]["score"] == rows[1]["score"]
        and not any(item.page and item.score >= 3 for item in result)
    ):
        for item in result:
            item.score = min(item.score, 2)
    return result


def different_edition(source, result):
    def language(s):
        s = s.lower()
        if re.search(r"中国翻[訳譯译]|中[文国國]|漢化|汉化|chinese", s):
            return "zh"
        if re.search(r"スペイン|spanish|español", s):
            return "es"
        if re.search(r"英訳|英語|english", s):
            return "en"
        if re.search(r"日本語|日版|日文|japanese", s):
            return "ja"
        if re.search(r"韓国|韩文|korean", s):
            return "ko"
        if re.search(r"翻[訳譯译]|translated", s):
            return "other"
        return ""

    a, b = language(source), language(result)
    return bool(a and b and a != b)


def _online_eh(job, pages, gid, work, credit):
    # A gallery ID can identify the scan of a wraparound jacket. Search the
    # work itself when that scan is the only cover or the ID is outdated.
    rows = _eh_covers(gid, work, credit, job, pages, online=True)
    if gid and work and work != str(gid) and not any(r.score >= 3 for r in rows):
        more = _eh_covers(None, work, credit, job, pages, online=True)
        rows = more + [r for r in rows if not any(t.path == r.path for t in more)]
    return sorted(
        (r for r in rows if not (r.page == 1 and r.width >= r.height)), key=lambda r: -r.score
    )[:3]


@cover_limits.guarded
def find(
    title,
    author="",
    link="",
    *,
    job=None,
    pages=(),
    local_only=False,
    keyword="",
    eh_author=None,
    online=False,
):
    CACHE.mkdir(parents=True, exist_ok=True)
    if link:
        match = GALLERY.fullmatch(link)
        if match:
            row = gallery_art((int(match[1]), match[2]), title)
        else:
            parsed = safe_network.public_url(link)
            if parsed.scheme != "https" or parsed.hostname in {"e-hentai.org", "www.e-hentai.org"}:
                raise CoverLookupError("请输入完整的 EH 画廊链接或 HTTPS 图片地址")
            row = _cache_row(
                dict(
                    label=title,
                    provider="指定图片",
                    url=link,
                    source=link,
                    score=1,
                    allow_wide=True,
                )
            )
        if not row:
            raise CoverLookupError("无法读取封面，请检查链接或选择本地图片")
        return [row]
    if eh_author is not None and not local_only:
        text = keyword.strip()
        if text.isdecimal() and len(text) <= 12:
            gid, work = int(text), ""
        else:
            gid, work = eh_search.number(text), eh_search.work_name(text)
        return _eh_covers(gid, work, eh_author.strip(), job, pages, online=online)
    if job and not keyword:
        name = eh_search.source_name(job)
        gid = eh_search.number(name)
        data = sidecars(job, pages)
        pair, front = source_info(data)
        if pair and gid and gid != pair[0]:
            pair = None
        local = None
        try:
            local = local_art(job, pages, data, front)
        except ValueError, OSError, KeyError:
            pass
        if local:
            try:
                if same_first_page(job, pages, local):
                    local.page = 1
            except ValueError, OSError, KeyError:
                pass
        if local_only:
            if not local:
                raise CoverLookupError("未找到内附封面，可在页面预览中选一页作为封面")
            return [local]
        if online:
            inferred = comic_name(name)[1]
            work = eh_search.work_name(title)
            if (
                gid
                or pair
                or inferred
                or ".ehviewer" in data
                or re.match(r"^[（(]C\d+[）)]", name, re.I)
            ):
                gid = gid or (pair[0] if pair else None)
                if local and local.width >= local.height and work and work != str(gid):
                    # A second lookup of the scanned jacket cannot improve it.
                    gid = None
                rows = _online_eh(job, pages, gid, work, author.strip() or inferred)
                if rows:
                    return rows
                raise CoverLookupError("EH 未找到独立封面，已保留原图")
            try:
                rows = cover_limits.memo(("catalog", work, author), lambda: _catalog(work, author))
            except CoverLookupError:
                rows = []
            if rows and rows[0].score >= 2:
                return rows
            try:
                return _online_eh(job, pages, None, work, author.strip()) or rows
            except CoverLookupError:
                if rows:
                    return rows
                raise
        if local and local.page:
            return [local]
        if pair:
            try:
                row = gallery_art(pair, title)
                if row and same_first_page(job, pages, row):
                    row.page = 1
                    return [row]
                if row and (not local or row.width * row.height > local.width * local.height):
                    return [row]
            except Exception:
                if not local:
                    raise CoverLookupError(eh_search.OFFLINE) from None
            if not local:
                raise CoverLookupError("没有可用的 EH 封面，已保留原图")
        if local:
            return [local]
        inferred = comic_name(name)[1]
        credit = author.strip() or inferred
        has_eh_name = bool(
            gid or inferred or ".ehviewer" in data or re.match(r"^[（(]C\d+[）)]", name, re.I)
        )
        if has_eh_name or credit:
            rows = _eh_covers(gid, eh_search.work_name(title), credit, job, pages)
            if rows:
                return rows
            if has_eh_name:
                raise CoverLookupError("EH 未找到公开画廊，可在封面菜单中修改搜索词")
    return _catalog(keyword.strip() or eh_search.work_name(title), author)


def _catalog(q, author):
    if not norm(q):
        return []
    results = []
    success = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [
            pool.submit(lambda fn: list(fn(q)), fn) for fn in (search_md, search_jikan, search_bgm)
        ]
        for future in futures:
            try:
                results.extend(future.result())
                success += 1
            except Exception:
                continue
    if not success:
        raise CoverLookupError("漫画搜索服务暂时不可用，请稍后重试")
    ranked = []
    wanted = _title_key(q)
    if not wanted:
        return []
    for titles, creator, url, provider, source in results:
        labels = [label for label in titles if label]
        if not labels:
            continue
        candidates = [(name, _title_key(name)) for name in labels]
        exact = next((name for name, key in candidates if key == wanted), None)
        near = (
            next((name for name, key in candidates if _transposed(wanted, key)), None)
            if not exact
            else None
        )
        if not exact and not near and not any(wanted in key for _, key in candidates):
            continue
        match = bool(norm(author) and norm(author) == norm(creator))
        score = 3 if exact and match else 2 if exact else 1
        ranked.append(
            dict(
                label=exact or near or labels[0],
                author=creator,
                score=score,
                url=url,
                provider=provider,
                source=source,
                match="书名与作者匹配" if score == 3 else "书名匹配" if exact else "候选",
            )
        )
    selected = sorted(ranked, key=lambda r: -r["score"])
    if not author and sum(r["score"] == 2 for r in selected) == 1:
        selected[0]["score"] = 3
    unique = {}
    for row in selected:
        unique.setdefault(row["url"], row)
    top = list(unique.values())[:5]
    covers = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for future in [pool.submit(_cache_row, row) for row in top]:
            try:
                art = future.result()
                if art and not any(art.path == other.path for other in covers):
                    covers.append(art)
            except Exception:
                continue
    if ranked and not covers:
        raise CoverLookupError("找到了作品，但封面下载失败。请重试或选择本地图片")
    return covers[:3]
