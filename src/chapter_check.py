# SPDX-License-Identifier: AGPL-3.0-only
"""Review chapter boundaries and prepare user-confirmed title corrections."""

import re
import unicodedata
from pathlib import Path
from core import Chapter, decode_bytes
from review import number, chapter_marker, CANDIDATE


def gaps(chapters):
    from review import sequence_issues

    for issue in sequence_issues(chapters):
        if issue.kind == "gap" and issue.unit == "章":
            yield issue.left, issue.index, issue.start, issue.stop


def corrected_title(title, n):
    marker = chapter_marker(title)
    if not marker:
        raise ValueError("未识别章号")
    raw = marker[1]
    if raw.isdecimal():
        digits = str(n).zfill(len(raw)) if raw.startswith(("0", "０")) else str(n)
        if raw[0] in "０１２３４５６７８９":
            digits = digits.translate(str.maketrans("0123456789", "０１２３４５６７８９"))
    else:
        table = "零一二三四五六七八九"

        def chinese(value):
            if value >= 10000:
                high, low = divmod(value, 10000)
                return (
                    chinese(high)
                    + "万"
                    + (("零" if low < 1000 else "") + chinese(low) if low else "")
                )
            out = ""
            for i, ch in enumerate(str(value)):
                pos = len(str(value)) - 1 - i
                if ch != "0":
                    if i and str(value)[i - 1] == "0":
                        out += "零"
                    if not (i == 0 and pos == 1 and ch == "1"):
                        out += table[int(ch)]
                    out += ("", "十", "百", "千")[pos]
            return out or "零"

        if len(raw) > 1 and not re.search("[十百千万]", raw):
            digits = "".join(table[int(c)] for c in str(n))
        else:
            digits = chinese(n)
        if "〇" in raw:
            digits = digits.replace("零", "〇")
    return title[: marker.start(1)] + digits + title[marker.end(1) :]


def candidates(chapters, issue=None):
    matches = []
    for left, right, start, stop in gaps(chapters):
        if issue is not None and issue.index != right:
            continue
        by_number = {}
        for ch in chapters[left:right]:
            for offset, line in enumerate(ch.text.split("\n"), 1):
                title = unicodedata.normalize("NFKC", line.strip())
                if len(title) > 64 or re.search(r"[。！？!?，；]", title):
                    continue
                m = CANDIDATE.fullmatch(title)
                if m:
                    n = number(m[1])
                    if n is not None and start <= n <= stop:
                        by_number.setdefault(n, []).append(ch.line + offset)
        ordered = [(n, values[0]) for n, values in sorted(by_number.items()) if len(values) == 1]
        if [x[1] for x in ordered] == sorted(x[1] for x in ordered):
            matches.extend(line for n, line in ordered)
    return matches


def supplement(book, job):
    for before, records in job.supplements.items():
        if not isinstance(records, list):
            raise ValueError("补充章节无效")
        pos = next((ix for ix, ch in enumerate(book.chapters) if str(ch.line) == before), None)
        if pos is None:
            raise ValueError("原目录已变更，请重新确认补入位置")
        base = book.chapters[pos]
        for i, record in enumerate(records):
            title, body = record
            book.chapters.insert(
                pos + i, Chapter(title, body, -100000000 - len(book.chapters), base.level)
            )
            book.characters += len(body)


def read_missing(path, n):
    p = Path(path)
    if p.suffix.lower() != ".txt" or p.stat().st_size > 4 * 1024**2:
        raise ValueError("请选择 4 MiB 以内的单章 TXT")
    text, _ = decode_bytes(p.read_bytes())
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not text.strip():
        raise ValueError("章节文件为空")
    first, _, body = text.partition("\n")
    match = chapter_marker(first.strip())
    if match and (match[2] != "章" or number(match[1]) != n):
        raise ValueError("文件首行的章号与待补章号不同")
    if any(chapter_marker(s.strip()) for s in body.splitlines()):
        raise ValueError("文件中有多个章节，请只选择缺少的一章")
    if match and not body.strip():
        raise ValueError("补入文件只有标题，没有正文")
    return [first.strip(), body] if match else [f"第{n}章", text]
