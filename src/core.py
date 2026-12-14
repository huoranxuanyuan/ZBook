# SPDX-License-Identifier: AGPL-3.0-only
"""Text parsing and book metadata. Independent of UI and export backends."""

from __future__ import annotations
from dataclasses import dataclass, field, asdict
from pathlib import Path
import codecs
import re
import unicodedata
import uuid

from chapter_rules import RULES

ENCODINGS = ("自动", "utf-8", "gb18030", "big5", "utf-16", "utf-16le", "utf-16be")

NUM = r"0-9０-９零〇○一二三四五六七八九十百千万亿两壹贰叁肆伍陆柒捌玖拾佰仟"
NUMBERED = re.compile(rf"^第\s*[{NUM}]+\s*([章回节卷集部篇])(?:\s*.*)?$")


def instalment(title):
    part = re.search(
        r"(?:[（(\[【 ]|^|(?<=[章回节]))(上|中|下|[一二三四五六七八九十\d]+)(?:篇|部|集)?[）)\]】 ]*$",
        title,
    )
    if not part:
        part = re.search(r"([上中下])(?:篇|部|集)$", title)
    return part[1] if part else None


CHAPTER_MARKER = re.compile(rf"第\s*([{NUM}]+)\s*([章回节])")
ENGLISH = re.compile(r"^(chapter|part|volume|book)\s+(?:\d+|[IVXLCDM]+)\b.*$", re.I)
SPECIAL = re.compile(
    r"^(?:序章|序言|前言|楔子|引子|内容简介|作品简介|后记|尾声|终章|番外|附录|完本感言|完结感言)(?:\s|[：:·、（(\d一二三四五六七八九十]|$).*"
)
EDITION = re.compile(
    r"(?:校对|精校|读校|全本|完本|完结|完整版|无删减|全番外|无忧|整理|修订|全卷|全集|TXT|txt)"
)


@dataclass
class Metadata:
    title: str
    author: str = ""
    source: str = "文件名"
    confidence: str = "明确"
    notes: list[str] = field(default_factory=list)
    author_source: str = ""


@dataclass
class Chapter:
    title: str
    text: str
    line: int
    level: int = 1
    kind: str = "chapter"


@dataclass
class ParsedBook:
    metadata: Metadata
    chapters: list[Chapter]
    encoding: str
    characters: int
    warnings: list[str] = field(default_factory=list)
    shared_patterns: list[str] | None = None
    pictures: dict[str, str] = field(default_factory=dict)
    media_source: str = ""
    language: str = "zh-CN"


def chapter_totals(book):
    """Use the same units in the queue, preview and conversion report."""
    chapters = sections = 0
    for chapter in book.chapters:
        if chapter.kind != "chapter":
            continue
        marker = CHAPTER_MARKER.match(chapter.title) if chapter.level > 1 else None
        if marker and marker[2] == "节":
            sections += 1
        else:
            chapters += 1
    if chapters:
        return chapters, sections
    if sections:
        return sections, 0
    return int(bool(book.chapters) and not any(c.kind == "volume" for c in book.chapters)), 0


def count_chapters(book):
    return chapter_totals(book)[0]


@dataclass
class BookJob:
    path: str
    title: str
    author: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    selected: bool = True
    encoding: str = "自动"
    rule: str = "自动（中文 / 英文）"
    custom_regex: str = ""
    cover_path: str = ""
    cover_source: str = ""
    cover_mode: str = "auto"
    status: str = "待转换"
    notes: list[str] = field(default_factory=list)
    chapter_count: int = 0
    chapter_titles: dict[str, str] = field(default_factory=dict)
    preview_patterns: list[str] | None = None
    kind: str = "novel"
    cover_page: int = 1
    direction: str = "ltr"
    device: str = "leaf5"
    merge_folders: bool = False
    sources: list[str] = field(default_factory=list)
    section_order: list[str] = field(default_factory=list)
    section_rule: str = "clean"
    recovered: list[int] = field(default_factory=list)
    body_lines: list[int] = field(default_factory=list)
    supplements: dict[str, list[list[str]]] = field(default_factory=dict)
    pinned_page: str = ""
    author_source: str = ""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        keys = cls.__dataclass_fields__
        return cls(**{k: v for k, v in data.items() if k in keys})


def _clean_edition(value):
    def replace(m):
        return "" if EDITION.search(m.group(0)) else m.group(0)

    return re.sub(r"[（(【\[].*?[）)】\]]", replace, value).strip(" _-\t")


def opening_credit(title, header):
    """Read a byline only from front matter, never from later chapters."""
    area = re.split(rf"(?m)^[ \t\u3000]*第\s*[{NUM}]+\s*[章回卷集节]", header[:8000], maxsplit=1)[0]
    hm = re.search(
        r"(?im)(?:^|[ \t\u3000]|^《[^》\r\n]{1,100}》)(?:作[ \t\u3000]*者|著者|原著|author)[ \t\u3000]*[:：][ \t\u3000]*([^\r\n]{1,100})",
        area,
    )
    if hm:
        name = re.split(r"[,，;；|][ \t]*(?:字数|状态|类型|类别|简介|来源|网址)[ \t]*[:：]", hm[1])[
            0
        ].strip()
        return re.sub(r"[ \t\u3000]+著$", "", name)
    for text in area.splitlines()[:12]:
        text = text.strip()
        if not text or text.strip("《》") == title:
            continue
        match = re.fullmatch(
            r"(?:《"
            + re.escape(title)
            + r"》|"
            + re.escape(title)
            + r")[ \t\u3000]+(.{1,30})[ \t\u3000]+著",
            text,
        )
        if match:
            return match[1].strip()
        match = re.fullmatch(r"([^\s，。！？：:；、]{1,24})[ \t\u3000]+(?:著|著作|原著)", text)
        if match:
            return match[1]
        if len(text) > 50 or re.search(r"[。！？]", text):
            break
    return ""


def parse_metadata(filename, header=""):
    stem = Path(filename).stem.strip()
    notes = []
    if stem.startswith("句号-"):
        stem = stem[3:]
        notes.append("移除了已知整理前缀“句号-”")
    explicit = re.search(r"(?:作者|作\s*者)\s*[:：]\s*(.+)$", stem)
    author = ""
    body = stem
    guessed_pair = False
    if explicit:
        author = _clean_edition(explicit.group(1)).strip(" 《》")
        body = stem[: explicit.start()].rstrip()
    bracket = re.search(r"《([^》]+)》", body)
    if bracket:
        title = bracket.group(1).strip()
        remainder = _clean_edition(body[bracket.end() :])
    else:
        # Genre and author bracket style: 〔仙侠〕书名〔作者〕.
        body = re.sub(
            r"^〔(?:仙侠|玄幻|都市|科幻|奇幻|历史|武侠|游戏|言情|轻小说|悬疑)〕", "", body
        )
        tail = re.search(r"〔([^〕]+)〕$", body)
        if tail and not author:
            author = tail.group(1).strip()
            body = body[: tail.start()]
        title = _clean_edition(body)
        remainder = ""
        # Only split visibly separated names; bare hyphens may belong to a title.
        sep = re.fullmatch(r"(.+?)\s+(?:-|—|–)\s+([^\s]{1,30})", title)
        if sep and not author:
            title, author = sep.groups()
            guessed_pair = True
    confidence = "明确"
    if not author and remainder and len(remainder) <= 24:
        author = remainder
        confidence = "待核对"
        notes.append("将书名后、版本标记外的文字识别为作者，请核对")
    if not bracket and not explicit and not author:
        # 书名（版本标记）后面的短文本可能是作者。
        m = re.fullmatch(r"(.+?)[（(]([^）)]+)[）)]\s*([^\s（()）]{1,24})", stem)
        if m and EDITION.search(m.group(2)):
            title, author = m.group(1).strip(), m.group(3).strip()
            confidence = "待核对"
            notes.append("按版本标记后的尾部识别作者，请核对")
    title = re.sub(r"(?:精校板|精校版|校对版|精校全本|校对全本)$", "", title).strip()
    header_author = opening_credit(title, header)
    from_header = False
    if header_author and (not author or guessed_pair or confidence == "待核对"):
        author = header_author
        from_header = True
        notes.append("作者来自正文开头")
    elif guessed_pair:
        notes.append("按“书名 - 作者”识别，请核对")
    if not author:
        header_area = re.split(
            rf"(?m)^[ \t\u3000]*第\s*[{NUM}]+\s*[章回卷集节]", header[:8000], maxsplit=1
        )[0]
        lines = [line.strip() for line in header_area.splitlines() if line.strip()]
        for i, line in enumerate(lines[:-2]):
            if (
                line.strip("《》") == title
                and len(lines[i + 1]) <= 24
                and re.fullmatch(r"[\d.]+[万千亿]?字", lines[i + 2])
            ):
                author = lines[i + 1]
                confidence = "待核对"
                from_header = True
                notes.append("从书名与字数之间的独立行识别作者，请核对")
                break
    if not author:
        confidence = "待核对"
        notes.append("未识别作者，可在“编辑信息”中补充")
    if not title:
        title = Path(filename).stem
        confidence = "待核对"
    if (
        explicit
        and header_author
        and unicodedata.normalize("NFKC", author) != unicodedata.normalize("NFKC", header_author)
    ):
        notes.append("文件名作者与正文作者不同，保留文件名值，请核对")
        confidence = "待核对"
    return Metadata(
        title.strip(),
        author.strip(),
        "文件名 / 正文头部" if from_header else "文件名",
        confidence,
        notes,
        "book" if from_header else "explicit" if explicit else "",
    )


def decode_bytes(data, encoding="自动"):
    if encoding != "自动":
        return data.decode(encoding, errors="strict"), encoding
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig"), "utf-8-sig"
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16"), "utf-16"
    if b"\0" in data[:1000]:
        for enc in ("utf-16le", "utf-16be"):
            try:
                text = data.decode(enc)
                if re.search(rf"第[{NUM}]+章", text[:30000]):
                    return text, enc
            except UnicodeError:
                pass
        raise ValueError("检测到空字节，无法可靠识别编码；请在设置中选择 UTF-16LE 或 UTF-16BE")
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeError:
        pass
    # Big5 can be completely valid GB18030. Score a few windows, then decode once.
    candidates = []
    for enc in ("gb18030", "big5"):
        try:
            text = data.decode(enc)
        except UnicodeError:
            continue
        sample = text[:12000] + text[len(text) // 2 : len(text) // 2 + 3000] + text[-3000:]
        common = "的一是不了我有他她这這个個们們你在到說说去和也上就人看时時要下出能好没沒后後会會都来來里裡又得很那但么麼为為着著自己風风第章卷回書书"
        score = sum((2 if c in common else -6 if "\ue000" <= c <= "\uf8ff" else 0) for c in sample)
        score += min(50, len(re.findall(rf"第[{NUM}]+[章回卷节節]", sample))) * 15
        candidates.append((score, enc))
    if candidates:
        candidates.sort(reverse=True)
        score, enc = candidates[0]
        if (
            len(candidates) > 1
            and score == candidates[1][0]
            and score <= 0
            and data.decode("big5") != data.decode("gb18030")
        ):
            raise ValueError("Big5 和 GB18030 编码难以区分，请在设置中指定 TXT 编码")
        return data.decode(enc), enc
    from charset_normalizer import from_bytes

    detected = from_bytes(data).best()
    if detected and detected.encoding and detected.chaos < 0.1:
        return str(detected), detected.encoding
    raise ValueError("无法可靠识别文本编码，请在设置中手动选择 TXT 编码")


VOLUME_TOKEN = rf"(?:第\s*[{NUM}]+\s*(?:部分|卷|集|部|篇)|卷\s*[{NUM}]+|[上中下序终]卷)"
VOLUME_PREFIX = re.compile(rf"^(?P<marker>{VOLUME_TOKEN})(?P<tail>.*)$")
VOLUME_ENGLISH = re.compile(
    r"^(?P<marker>(?P<unit>part|volume|book)\s+(?:\d+|[IVXLCDM]+))(?P<tail>.*)$", re.I
)


def volume_heading(text):
    """Recognize title-shaped volume markers, never arbitrary words like 部族."""
    value = re.sub(r"^正文[\s：:]*", "", text.strip("\ufeff \t\u3000"))
    if not value or len(value) > 70:
        return None
    match = VOLUME_PREFIX.fullmatch(value) or VOLUME_ENGLISH.fullmatch(value)
    if not match:
        return None
    marker, raw_tail = match["marker"], match["tail"]
    # A separator (or an immediately attached chapter marker) is required.
    # 第一部族、第二部分是、第二卷就写 are prose, regardless of punctuation.
    if (
        raw_tail
        and raw_tail[0] not in " \t\u3000：:、·.-（(【["
        and not CHAPTER_MARKER.match(raw_tail)
    ):
        return None
    tail = raw_tail.strip(" \t\u3000：:、·.-")
    chapter = CHAPTER_MARKER.search(tail)
    if chapter:
        chapter_text = tail[chapter.start() :].strip()
        if (
            "。" in chapter_text.rstrip("。")
            or chapter_text.count("”") > chapter_text.count("“")
            or chapter_text.count("」") > chapter_text.count("「")
        ):
            return None
    middle = tail[: chapter.start()].strip(" \t\u3000：:、·.-") if chapter else tail
    if len(middle) > 48 or re.search(r"[。；;“”「」]|\.{3}|…", middle):
        return None
    note = middle.strip("（）()【】[] \t")
    if re.fullmatch(r"(?:完|终|结束|完结|卷终|本卷完|本卷结束|全文完)", note):
        return None
    if re.search(r"创作后期|创作总结|本卷总结|修改说明|修订说明|完结感言|更新通知", middle):
        return None
    chinese = re.search(r"(部分|卷|集|部|篇)$", marker)
    family = chinese[1] if chinese else match.groupdict().get("unit", "卷").casefold()
    return {
        "marker": marker,
        "family": family,
        "title": (marker + " " + middle).strip(),
        "chapter": tail[chapter.start() :].strip() if chapter else None,
    }


def heading_kind(text, rule, custom=None):
    s = text.strip("\ufeff \t\u3000")
    s = re.sub(r"^正文[\s：:]*", "", s)
    if not s or len(s) > 70:
        return None
    if custom is not None:
        if heading_kind(s, "自动（中文 / 英文）", None) == "volume":
            return "volume"
        return "chapter" if custom.fullmatch(s) else None
    volume = volume_heading(s)
    if volume:
        return "chapter" if volume["chapter"] else "volume"
    match = NUMBERED.fullmatch(s)
    if match:
        if match.group(1) in ("卷", "集", "部", "篇"):
            return None
        if "。" in s.rstrip("。") or (s.endswith("。") and re.search(r"[章回节][^\s　:：]", s)):
            return None
        return "chapter"
    if "。" in s:
        return None
    match = ENGLISH.fullmatch(s)
    if match:
        return "chapter" if match.group(1).lower() == "chapter" else None
    if re.fullmatch(
        r"(?:间章|幕间|幕間|間章|終章|あとがき|プロローグ|エピローグ|序話|外伝|閑話|特別編)(?:[ \t　:：·（(].*)?",
        s,
    ) or re.fullmatch(rf"第\s*[{NUM}]+\s*(?:話|话|幕)(?:[ \t　:：·（(].*)?", s):
        return "chapter"
    if SPECIAL.fullmatch(s):
        return "intro" if re.match(r"^(?:内容简介|作品简介|前言|序言)", s) else "chapter"
    if rule == "数字标题" and re.fullmatch(r"\d{1,5}(?:[.、：:]\s*|\s+).{1,55}", s):
        return "chapter"
    return None


def volume_boundaries(lines, kinds, heading_levels=None):
    """Require chapter context, an explicit document heading, or an isolated series."""
    candidates = {
        index: volume_heading(line) for index, line in enumerate(lines) if kinds[index] == "volume"
    }
    families = {}
    for info in candidates.values():
        if info:
            families.setdefault(info["family"], set()).add(re.sub(r"\s+", "", info["marker"]))
    accepted = set()
    for index, info in candidates.items():
        if not info:
            continue
        if (heading_levels or {}).get(index + 1):
            accepted.add(index)
            continue
        nonempty = 0
        characters = 0
        next_chapter = False
        for other in range(index + 1, len(lines)):
            if not lines[other].strip():
                continue
            nonempty += 1
            characters += len(lines[other])
            if nonempty > 12 or characters > 2400:
                break
            if kinds[other] == "chapter":
                next_chapter = True
                break
            if kinds[other] == "volume":
                break
        before_blank = index == 0 or not lines[index - 1].strip()
        after_blank = index + 1 == len(lines) or not lines[index + 1].strip()
        unindented = lines[index] == lines[index].lstrip("\ufeff \t\u3000")
        isolated = before_blank and (after_blank or unindented)
        if next_chapter or isolated and len(families.get(info["family"], ())) >= 2:
            accepted.add(index)
    return accepted


def automatic_volumes(chapters):
    """Separate actual combined volume/chapter headings without fabricating body headings."""

    def key(title):
        info = volume_heading(title)
        return re.sub(r"\s+", "", info["marker"] if info else title).casefold()

    result = []
    active = None
    for chapter in chapters:
        if chapter.kind == "volume":
            active = key(chapter.title)
            chapter.level = 1
        elif chapter.kind == "chapter":
            info = volume_heading(chapter.title)
            if info and info["chapter"]:
                found = key(info["title"])
                if active != found:
                    result.append(Chapter(info["title"], "", -chapter.line, 1, "volume"))
                    active = found
                chapter.title = info["chapter"]
            if active is not None:
                chapter.level = 2
        elif active is not None:
            chapter.level = 2
        result.append(chapter)
    return result


def parse_text(
    text,
    metadata,
    encoding="utf-8",
    rule="自动（中文 / 英文）",
    custom_regex="",
    heading_levels=None,
    shared_patterns=None,
    body_lines=(),
):
    # CRCRLF occurs in several real files. Normalize line boundaries, not wording.
    text = text.replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    if not text.strip("\ufeff \t\n\r\u3000\u00a0").strip():
        raise ValueError("源文件只有空白字符")
    custom = None
    if rule == "自定义正则":
        if not custom_regex.strip():
            raise ValueError("请填写自定义章节正则")
        if len(custom_regex) > 300:
            raise ValueError("章节正则过长")
        from safe_regex import HeadingPattern

        custom = HeadingPattern(custom_regex)
    chapters = []
    content = []
    current_title, current_kind, current_line = "前言", "intro", 1
    current_level = 1
    has_volume = False
    lines = text.split("\n")
    from chapter_rules import SUPPLEMENT, SupplementalChapters

    additions = (
        SupplementalChapters(custom_regex, snapshot=shared_patterns) if rule == SUPPLEMENT else None
    )
    kinds = []
    for line in lines:
        kind = heading_kind(line, rule, custom)
        if kind is None and additions is not None and additions.matches(line):
            kind = "chapter"
        kinds.append(kind)
    ignored = set(body_lines)
    if rule == "自动（中文 / 英文）":
        from review import prose_lines

        ignored.update(n for n in prose_lines(lines, kinds) if n not in (heading_levels or {}))
    for idx in ignored:
        if 0 < idx <= len(kinds):
            kinds[idx - 1] = None
    accepted_volumes = volume_boundaries(lines, kinds, heading_levels)
    for number, line in enumerate(lines, 1):
        kind = kinds[number - 1]
        rejected_volume = kind == "volume" and number - 1 not in accepted_volumes
        if rejected_volume:
            kind = None
        hinted = (
            (heading_levels or {}).get(number)
            if custom is None and rule.startswith("自动")
            else None
        )
        if number in ignored or line.strip().strip("《》") == metadata.title:
            hinted = None
        if hinted and not rejected_volume:
            kind = kind or "chapter"
        if kind:
            stripped = line.strip()
            current_marker = CHAPTER_MARKER.search(current_title)
            next_marker = CHAPTER_MARKER.search(stripped)
            same_marker = (
                custom is None
                and current_kind == kind == "chapter"
                and current_marker
                and next_marker
                and current_marker.groups() == next_marker.groups()
            )
            if same_marker:
                # Keep matching running headers in prose, but separate named instalments.
                parts = [instalment(name) for name in (current_title, stripped)]
                if all(parts) and parts[0] != parts[1]:
                    same_marker = False
                elif current_marker.start() == next_marker.start() == 0 and any(
                    s.strip() for s in content
                ):
                    old = current_title[current_marker.end() :].strip()
                    suffix = stripped[next_marker.end() :]
                    if (
                        old
                        and suffix.strip()
                        and suffix[:1].isspace()
                        and not suffix.strip().startswith(old)
                        and not re.search(r"[，。；]", suffix)
                    ):
                        same_marker = False
            next_volume = volume_heading(stripped) if kind == "chapter" else None
            if same_marker and next_volume and next_volume["chapter"]:
                current_volume = volume_heading(current_title)
                if not current_volume or current_volume["marker"] != next_volume["marker"]:
                    same_marker = False
            repeated = (
                stripped.startswith(current_title) if custom is None else stripped == current_title
            )
            if current_kind != "intro" and (
                same_marker or repeated and not any(part.strip() for part in content)
            ):
                content.append(line)
                continue
            if any(part.strip() for part in content) or chapters or current_kind != "intro":
                chapters.append(
                    Chapter(
                        current_title, "\n".join(content), current_line, current_level, current_kind
                    )
                )
            current_title, current_kind, current_line = line.strip(), kind, number
            if kind == "volume":
                has_volume = True
            current_level = hinted or (2 if has_volume and kind == "chapter" else 1)
            content = []
        else:
            content.append(line)
    if content or chapters:
        chapters.append(
            Chapter(current_title, "\n".join(content), current_line, current_level, current_kind)
        )
    if not chapters:
        chapters = [Chapter(metadata.title, text, 1)]
    if len(chapters) == 1 and chapters[0].kind == "intro":
        chapters[0].title = metadata.title
    chapters = automatic_volumes(chapters)
    parent_level = None
    for ch in chapters:
        if ch.kind == "volume":
            parent_level = None
        elif ch.kind == "chapter":
            if re.match(rf"^第\s*[{NUM}]+\s*节", ch.title):
                if parent_level is not None:
                    ch.level = parent_level + 1
            else:
                parent_level = ch.level
    warnings = []
    count = sum(c.kind == "chapter" for c in chapters)
    if count == 0:
        warnings.append("未识别到章节标题，将完整正文作为一章导出；可切换章节规则")
    if len(chapters) > max(30, len(lines) // 6):
        warnings.append("章节密度偏高，可能把正文误识别为标题，请预览目录")
    if any(len(c.text) > 180000 for c in chapters):
        warnings.append("存在较长章节，导出时会自动分页，保留全部正文")
    return ParsedBook(
        metadata,
        chapters,
        encoding,
        len(text),
        warnings,
        additions.shared_patterns if additions else None,
        language=(
            "ja"
            if len(re.findall(r"[ぁ-ヿ]", text[:10000])) >= 5
            else ("zh-Hant" if encoding.lower() == "big5" else "zh-CN")
        ),
    )


def document_metadata(path, document):
    metadata = parse_metadata(Path(path).name, document.text[:12000])
    visible_title = re.search(r"(?m)^\s*《([^》\n]{1,100})》\s*$", document.text[:4000])
    hint = document.title_hint or (visible_title[1] if visible_title else "")
    if hint and not re.search(r"《[^》]+》|作者\s*[:：]", Path(path).stem):
        metadata.title = hint
        metadata.source = "文档标题 / 文件名"
        metadata.notes.append("书名来自文档标题")
    return metadata


def read_book(
    path,
    encoding="自动",
    rule="自动（中文 / 英文）",
    custom_regex="",
    title=None,
    author=None,
    shared_patterns=None,
    recovered=(),
    body_lines=(),
):
    path = Path(path)
    document = None
    if path.suffix.lower() == ".txt":
        data = path.read_bytes()
        if not data:
            raise ValueError("源文件为空")
        text, detected = decode_bytes(data, encoding)
        metadata = parse_metadata(path.name, text[:12000])
    else:
        from input_sources import read_document

        document = read_document(path)
        text = document.text
        detected = document.format
        metadata = document_metadata(path, document)
    if title is not None:
        metadata.title = title.strip()
    if author is not None:
        metadata.author = author.strip()
    if not metadata.title:
        raise ValueError("书名不能为空")
    book = parse_text(
        text,
        metadata,
        detected,
        rule,
        custom_regex,
        {**(document.headings if document else {}), **{line: 1 for line in recovered}},
        shared_patterns,
        body_lines,
    )
    if document:
        book.pictures = document.pictures
        if book.pictures:
            book.media_source = str(path)
        book.warnings = list(dict.fromkeys(document.warnings + book.warnings))
    return book


def import_recognition(settings):
    """Read only supported import preferences, including pre-preference sessions."""
    options = settings.get("import_recognition")
    if not isinstance(options, dict):
        options = {}
    encoding = options.get("encoding")
    rule = options.get("rule")
    pattern = options.get("custom_regex")
    return {
        "encoding": encoding if encoding in ENCODINGS else "自动",
        "rule": rule if rule in RULES else RULES[0],
        "custom_regex": pattern if isinstance(pattern, str) else "",
    }


def new_job(path, *, encoding="自动", rule=RULES[0], custom_regex="", name_mode="auto"):
    path = Path(path).resolve()
    from comics import is_archive

    if is_archive(path) or path.is_dir():
        from naming import comic_name, EXT

        title, author = comic_name(path.name if path.is_dir() else EXT.sub("", path.name))
        return BookJob(
            str(path),
            title,
            author,
            kind="comic",
            cover_mode="page",
            cover_source="漫画第 1 页",
        )
    from ebooks import BOOKS, book_job

    if path.suffix.lower() in BOOKS:
        return book_job(path, name_mode=name_mode)
    if path.suffix.lower() == ".txt":
        with path.open("rb") as f:
            data = f.read(32000)
        header = ""
        if encoding == "自动":
            try:
                header = decode_bytes(data)[0]
            except ValueError, UnicodeError:
                pass
        choices = (
            ("utf-16",)
            if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
            else ("utf-8-sig", "gb18030")
        )
        if encoding != "自动":
            choices = (encoding,)
        for enc in (() if header else choices):
            try:
                header = codecs.getincrementaldecoder(enc)("strict").decode(data, final=False)
                break
            except UnicodeError:
                continue
        meta = parse_metadata(path.name, header.lstrip("\ufeff"))
    else:
        from input_sources import read_document

        encoding = "自动"
        meta = document_metadata(path, read_document(path, limit=16000))
    job = BookJob(
        str(path),
        meta.title,
        meta.author,
        encoding=encoding,
        rule=rule,
        custom_regex=custom_regex,
        notes=meta.notes,
        author_source=meta.author_source,
    )
    if name_mode != "auto":
        from naming import apply_name

        apply_name(job, name_mode)
    for candidate in (
        path.with_suffix(".jpg"),
        path.with_suffix(".png"),
        path.parent / "cover.jpg",
        path.parent / "cover.png",
    ):
        if candidate.is_file():
            if candidate.stem.lower() == "cover" and path.stem.lower() != "cover":
                from input_sources import SUPPORTED_SUFFIXES

                if any(
                    f != path
                    and f.suffix.lower() in SUPPORTED_SUFFIXES
                    and f.is_file()
                    and not f.name.startswith("~$")
                    for f in path.parent.iterdir()
                ):
                    job.notes.append("多本书共用目录，已跳过通用封面。可手动选择本地图片")
                    break
            job.cover_path = str(candidate)
            job.cover_source = "同目录图片"
            break
    return job


def read_job(job, *, use_preview_rules=False):
    from ebooks import BOOKS, preview

    if Path(job.path).suffix.lower() in BOOKS and job.kind != "comic":
        return preview(job)
    if job.kind == "comic":
        from comics import read_comic

        return read_comic(job)
    book = read_book(
        job.path,
        job.encoding,
        job.rule,
        job.custom_regex,
        job.title,
        job.author or None,
        shared_patterns=job.preview_patterns if use_preview_rules else None,
        recovered=job.recovered,
        body_lines=job.body_lines,
    )
    if job.supplements:
        from chapter_check import supplement

        supplement(book, job)
    for chapter in book.chapters:
        if chapter.kind != "volume":
            chapter.title = job.chapter_titles.get(str(chapter.line), chapter.title)
    return book


def safe_filename(text):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip(" .")
    if re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", text):
        text = "_" + text
    return text[:100] or "未命名"


def output_stem(job):
    # Keep bracketed artist credits once, including circles with a member name.
    title = job.title
    if job.kind == "comic" and job.author:
        from naming import comic_name

        if comic_name(title)[1] == job.author:
            return safe_filename(title)
    return safe_filename(title + (" - " + job.author if job.author else ""))
