# SPDX-License-Identifier: AGPL-3.0-only
"""Automatic offline checks of the recognized outline, without altering the manuscript."""

import re
from core import CHAPTER_MARKER, NUM, instalment, output_stem
import unicodedata
from collections import Counter
from dataclasses import dataclass

CANDIDATE = re.compile(rf"^[\s*#·【\[(（]*第?\s*([{NUM}]+)\s*(章)(?:$|[ \t　:：、.）)\]】·_-].*)")


def chapter_marker(title):
    return CHAPTER_MARKER.match(title) or CANDIDATE.fullmatch(unicodedata.normalize("NFKC", title))


def number(value):
    if value.isdecimal() and len(value) < 10:
        return int(value)
    if not re.fullmatch("[零〇一二三四五六七八九十百千两]+", value):
        return None
    part = total = 0
    for c in value:
        if c in "十百千":
            total += (part or 1) * {"十": 10, "百": 100, "千": 1000}[c]
            part = 0
        else:
            part = part * 10 + "零一二三四五六七八九".index(
                c.replace("〇", "零").replace("两", "二")
            )
    return total + part


@dataclass(frozen=True)
class Issue:
    kind: str
    left: int
    index: int
    line: int
    message: str
    start: int = 0
    stop: int = 0
    unit: str = "章"


def prose_lines(lines, kinds):
    """Reject an isolated narrative clause only between continuous, unlike headings."""
    marks = [i for i, k in enumerate(kinds) if k in ("chapter", "volume")]
    for a, b, c in zip(marks, marks[1:], marks[2:]):
        s = lines[b].strip()
        middle = CHAPTER_MARKER.match(s)
        if (
            not middle
            or middle[2] not in ("回", "章")
            or not re.match(r"\s*[，,；;]", s[middle.end() :])
        ):
            continue
        left = CHAPTER_MARKER.match(lines[a].strip())
        right = CHAPTER_MARKER.match(lines[c].strip())
        if not left or not right or left[2] != right[2] or left[2] == middle[2] or left[2] == "节":
            continue
        n = number(left[1])
        if n is not None and number(right[1]) == n + 1 and len(s) > 8:
            yield b + 1


def sequence_issues(chapters):
    previous = None
    markers = []
    for i, ch in enumerate(chapters):
        m = chapter_marker(ch.title) if ch.kind == "chapter" else None
        markers.append((number(m[1]), m[2]) if m else (None, ""))
    for i, ch in enumerate(chapters):
        n, unit = markers[i]
        if ch.kind == "volume":
            previous = None
            continue
        if unit == "节":
            continue
        if n is None:
            previous = None
            continue
        if previous is not None:
            j, prior, prev_unit = previous
            following = markers[i + 1] if i + 1 < len(markers) else (None, "")
            prefix = f"第 {ch.line} 行"
            if unit != prev_unit:
                if following == (prior + 1, prev_unit):
                    yield Issue("body", j, i, ch.line, f"{prefix}疑似正文被分章 · {ch.title[:36]}")
                    continue
                previous = (i, n, unit)
                continue
            if (
                n != prior + 1
                and following == (prior + 2, unit)
                and not instalment(ch.title)
                and not instalment(chapters[j].title)
            ):
                yield Issue(
                    "number",
                    j,
                    i,
                    ch.line,
                    f"{prefix}疑似错号 · 第 {n} {unit}，建议改为第 {prior+1} {unit}",
                    prior + 1,
                    prior + 1,
                    unit,
                )
                previous = (i, prior + 1, unit)
                continue
            if n > prior + 1:
                yield Issue(
                    "gap",
                    j,
                    i,
                    ch.line,
                    f"{prefix}前从第 {prior} {unit}跳到第 {n} {unit}",
                    prior + 1,
                    n - 1,
                    unit,
                )
            elif n < prior:
                yield Issue(
                    "back",
                    j,
                    i,
                    ch.line,
                    f"{prefix}章号回退 · 第 {prior} {unit} → 第 {n} {unit}，可能有新卷",
                )
            elif n == prior and not instalment(ch.title):
                yield Issue("repeat", j, i, ch.line, f"{prefix}章号重复 · 第 {n} {unit}")
        previous = (i, n, unit)


def inspect_book(book, issues=None):
    notes = list(book.warnings)
    if book.encoding == "漫画":
        return notes
    for c in book.chapters:
        if c.kind == "chapter" and not c.text.strip():
            notes.append(f"第 {c.line} 行《{c.title}》没有正文")
    notes.extend(
        x.message for x in (issues if issues is not None else sequence_issues(book.chapters))
    )
    return list(dict.fromkeys(notes))


def report(ui):
    rows = []
    flagged = 0
    names = {j.id: output_stem(j).casefold() for j in ui.jobs}
    counts = Counter(names.values())
    for job in ui.jobs:
        if job.id in ui.preparing:
            state = "识别中"
            issues = []
        elif job.id in ui.directory_errors:
            state = "识别失败"
            issues = [ui.directory_errors[job.id]]
            flagged += 1
        else:
            issues = list(ui.quality.get(job.id, []))
            issues.extend(
                x
                for x in job.notes
                if not ("共用" in x and (job.cover_path or job.cover_mode == "generated"))
                and any(
                    token in x for token in ("核对", "共用", "缺失", "已变化", "失败", "已失效")
                )
            )
            if not job.author and job.kind != "comic":
                issues.append("作者待确认，可在“编辑信息”中补充")
            cover = ui.queue_cover_label(job)
            if cover in ("图片待核对", "搜索失败", "未匹配 · 待补", "封面待确认"):
                issues.append("请核对封面")
            if job.cover_path and cover in ("待搜索封面", "封面已失效"):
                issues.append("封面文件不存在，请重新选择")
            if counts[names[job.id]] > 1:
                issues.append("有同名文件，导出时自动编号")
            issues = list(dict.fromkeys(issues))
            flagged += bool(issues)
            state = f"{job.chapter_count} " + ("页" if job.kind == "comic" else "章")
        rows.append((job, state, issues))
    return rows, flagged


def locate(ui, event):
    text = ui.quality_text
    row = int(text.index(f"@{event.x},{event.y}").split(".")[0])
    ref = ui.review_links.get(row)
    if ui.busy or not ref:
        return
    job_id, line = ref
    if not ui.tree.exists(job_id):
        return
    if line is not None and row in ui.review_actions:
        from studio import repair

        repair(ui, job_id, line)
        return
    if line:
        ui.preview_lines[job_id] = line
        ui.issue_target = job_id
    ui.workspace_tabs.select(0)
    if job_id == ui.current and ui.parsed and line:
        ui.display_book(ui.parsed)
    else:
        ui.follow_current_book(job_id)
    ui.chapter_tree.focus_set()


def recognition_alerts(ui):
    # Optional metadata and cover suggestions belong in the report, not the error count.
    return len(ui.import_issues) + sum(
        j.id not in ui.preparing and (j.id in ui.directory_errors or bool(ui.quality.get(j.id)))
        for j in ui.jobs
    )


def refresh(ui):
    ui.review_timer = None
    rows, flagged = report(ui)
    alerts = recognition_alerts(ui)
    ui.tree.mark_issues(
        {
            j.id
            for j in ui.jobs
            if j.id not in ui.preparing and (j.id in ui.directory_errors or ui.quality.get(j.id))
        }
    )
    ui.quality_label.set(f"质量报告  {alerts}" if alerts else "质量报告")
    text = ui.quality_text
    ui.review_links = {}
    ui.review_actions = set()
    offset = text.yview()[0]
    for widget in getattr(ui, "repair_buttons", []):
        widget.destroy()
    ui.repair_buttons = []
    text.configure(state="normal")
    text.delete("1.0", "end")
    if not rows and not ui.import_issues:
        text.insert("end", "导入后自动检查目录、文件和封面。", "heading")
    else:
        text.insert(
            "end",
            f"识别报告    {len(rows)} 本    ·    {flagged} 本有提示    ·    {len(ui.import_issues)} 项未导入\n\n",
            "heading",
        )
    for note in ui.import_issues:
        text.insert("end", str(note) + "\n", "warning")
    for job, state, issues in sorted(rows, key=lambda row: not bool(row[2])):
        line = next((int(m[1]) for issue in issues if (m := re.match(r"第 (\d+) 行", issue))), None)
        index = int(text.index("end-1c").split(".")[0])
        ui.review_links[index] = (job.id, line)
        label = f"《{job.title}》    {state}    ·    {ui.queue_cover_label(job)}"
        text.insert("end", label, "name")
        actionable = {
            x.message: x for x in ui.chapter_alerts.get(job.id, []) if x.message in issues
        }
        if ui.queue_cover_label(job) == "封面待确认":
            from studio import pending_cover
            from ui_widgets import SoftButton

            button = SoftButton(
                text, "选择封面", lambda key=job.id: pending_cover(ui, key), height=28, primary=True
            )
            ui.repair_buttons.append(button)
            text.window_create("end", window=button, padx=14)
        if actionable:
            from studio import repair
            from ui_widgets import SoftButton

            button = SoftButton(
                text,
                f"核对章节 · {len(actionable)}",
                lambda key=job.id: repair(ui, key),
                width=120,
                height=28,
                primary=True,
            )
            ui.repair_buttons.append(button)
            text.window_create("end", window=button, padx=14)
        text.insert("end", "\n")
        for msg, issue in actionable.items():
            row = int(text.index("end-1c").split(".")[0])
            ui.review_links[row] = (job.id, issue.line)
            ui.review_actions.add(row)
            text.insert("end", "  " + msg + "    ", ("warning", "action"))
            text.insert("end", "核对 ›\n", "name")
        other = [s for s in issues if s not in actionable]
        if other:
            row = int(text.index("end-1c").split(".")[0])
            ui.review_links[row] = (job.id, line)
            text.insert("end", "  ·  ".join(other) + "\n", "warning")
        elif not issues:
            text.insert("end", ("未发现明显异常" if state != "识别中" else "请稍候") + "\n", "ok")
        text.insert("end", "\n")
    text.configure(state="disabled")
    text.yview_moveto(offset)


def request(ui):
    if hasattr(ui, "quality_text") and getattr(ui, "review_timer", None) is None:
        ui.review_timer = ui.root.after(125, lambda: refresh(ui))
