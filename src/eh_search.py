# SPDX-License-Identifier: AGPL-3.0-only
"""Find public EH galleries with the search page, then verify their API metadata."""

from html import unescape
from html.parser import HTMLParser
import re
import unicodedata
from urllib.parse import urljoin, urlsplit
from pathlib import Path

import safe_network
import cover_limits
from covers import norm
from naming import comic_name, EXT

SITE = "https://e-hentai.org/"
API = "https://api.e-hentai.org/api.php"
GALLERY = re.compile(
    r"https://(?:www\.)?e-hentai\.org/g/(\d{1,12})/([a-f0-9]{10})/?(?:[?#].*)?", re.I
)
OFFLINE = "无法访问 EH，请检查网络或系统代理。已保留当前封面"
PREFIX = re.compile(r"^\s*(\d{4,12})(?:\s*[-_－–—.、]|\s+|(?=[\[【［])|$)")
MAX_RESULTS = 8


class LookupFailure(ValueError):
    """Only display these short messages, never expose request URLs or gallery tokens."""


def source_name(job):
    path = Path(job.path)
    if job.sources:
        return path.parent.name
    return path.name if path.is_dir() else EXT.sub("", path.name)


def number(name):
    match = PREFIX.match(name)
    return int(match[1]) if match else None


def work_name(text):
    if text.strip().isdecimal():
        return text.strip()
    text = PREFIX.sub("", text, count=1).strip()
    if not text:
        return ""
    name = comic_name(text, "clean")[0]
    # Only discard known bonus material after a separator. A plus can be part of a title.
    extra = r"(?:ラフ(?:イラスト)?集|イラスト集|複製原画|特典(?:イラスト|小冊子|ペーパー|漫画|画像)?|おまけ|插画集|插畫集|特典图|複製原畫|设定集|設定集|bonus(?: art(?:work)?)?|artbook)"
    cleaned = re.split(
        rf"(?i)\s*(?:[+＋,，、]|[（(]|[-－–—]\s+)\s*[「『【\[]?\s*{extra}(?=$|[\s、,，+＋。！)\]）】」』])",
        name,
        maxsplit=1,
    )[0].strip()
    return cleaned or name


class GalleryLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = {}
        self.query = None

    def handle_starttag(self, tag, attrs):
        if tag not in ("a", "input"):
            return
        d = dict(attrs)
        if tag == "input" and d.get("name") == "f_search":
            self.query = d.get("value")
        if tag == "a" and len(self.links) < MAX_RESULTS and d.get("href"):
            match = GALLERY.fullmatch(urljoin(SITE, d["href"]))
            if match:
                self.links.setdefault(int(match[1]), match[2])


def search_page(query):
    result = safe_network.get(SITE, params={"f_search": query}, budget=9, max_bytes=1_500_000)
    text = result.content.decode("utf-8", errors="replace")
    parser = GalleryLinks()
    parser.feed(text)
    parser.close()
    if parser.query != query:
        raise LookupFailure(OFFLINE)
    if not parser.links and not any(t in text for t in ("No hits found", "No unfiltered results")):
        raise LookupFailure("EH 未返回搜索结果，请检查网络或系统代理")
    return parser.links


def _key(s):
    return norm(unicodedata.normalize("NFKC", unescape(s)))


def _term(s, limit):
    text = re.sub(r'[\s"\\:]+', " ", s).strip()
    return 'title:"' + text[:limit].strip() + '"' if norm(text) else ""


def _match(item, gid, work, author):
    titles = [unescape(item.get(key) or "") for key in ("title_jpn", "title")]
    names = [_key(x) for x in titles if x]
    credit = _key(author)
    tags = [
        _key(t.partition(":")[2])
        for t in (item.get("tags") or [])
        if t.startswith(("artist:", "group:"))
    ]
    creators = [_key(comic_name(t)[1]) for t in titles if comic_name(t)[1]]
    author_ok = bool(credit and (credit in tags or credit in creators))
    wanted = "" if gid and work.strip() == str(gid) else _key(work)
    name_ok = any(wanted in name for name in names) if wanted else False
    exact = bool(wanted and any(_key(work_name(t.split(" | ")[0])) == wanted for t in titles))
    if gid:
        if item["gid"] == gid:
            if not wanted:
                return 5, "编号匹配"
            if credit and creators and not author_ok:
                return 2, "编号相同，请核对作者"
            if name_ok:
                return 5, "编号匹配"
            return 2, "编号相同，请核对书名"
        if name_ok:
            if author_ok and exact:
                return 4, "作者和作品名匹配"
            return 2, "画廊更新，请核对版本"
        return 1, "画廊更新，请核对版本"
    if exact and author_ok:
        return 3, "作者和作品名匹配"
    if name_ok:
        return 2, "作品名匹配"
    return 1, "请核对作品"


def _metadata(links, gid, work, author):
    if not links:
        return []
    pairs = [[n, key] for n, key in links.items()]
    reply = safe_network.get(API, gallery=pairs, budget=9, max_bytes=1_048_576).json()
    rows = []
    for item in reply.get("gmetadata", []):
        n = item.get("gid")
        if n not in links or item.get("error") or item.get("token", links[n]) != links[n]:
            continue
        thumb = item.get("thumb") or ""
        url = urlsplit(thumb)
        if url.scheme != "https" or (url.hostname or "").split(".")[-2:] not in (
            ["ehgt", "org"],
            ["e-hentai", "org"],
        ):
            continue
        score, label = _match(item, gid, work, author)
        rows.append(
            dict(
                label=unescape(item.get("title_jpn") or item.get("title") or work or str(n)),
                provider="EH",
                url=thumb,
                source=SITE,
                match=label,
                score=score,
                allow_wide=True,
            )
        )
    if not rows:
        raise LookupFailure("未能读取 EH 画廊信息，请检查网络或系统代理")
    return sorted(rows, key=lambda row: -row["score"])[:3]


def search(gid, work, author, *, title_only=False):
    """A successful number lookup sends no title. A true miss may use a title query."""
    try:
        if gid:
            links = search_page(f"gid:{gid}")
            if gid in links:
                links = {gid: links[gid]}
            if links:
                return _metadata(links, gid, work, author)
            if title_only:
                return []
        title = _term(work, 125)
        if not title:
            return []
        artist = "" if title_only else _term(author, 52)
        links = search_page(f"{artist} {title}") if artist else {}
        if not links:
            links = search_page(title)
        if not links and (artist or title_only):
            # A collected edition often has only the individual parts indexed.
            stem = re.sub(
                r"\s*\d{1,3}\s*[-－–~～]\s*\d{1,3}(?:全|巻|卷)?(?:\s*[+＋]\s*番外[篇編]?)?\s*$",
                "",
                work,
            ).strip()
            if stem != work and len(_key(stem)) >= 3:
                links = search_page(f"{artist} {_term(stem,125)}".strip())
        return _metadata(links, None, work, author)
    except cover_limits.Paused as exc:
        raise LookupFailure(str(exc)) from None
    except LookupFailure:
        raise
    except Exception:
        raise LookupFailure(OFFLINE) from None
