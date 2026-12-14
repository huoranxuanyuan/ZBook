# SPDX-License-Identifier: AGPL-3.0-only
"""Serial cover preparation; workers report values and never touch UI widgets."""

from pathlib import Path
import threading
import cover_limits
from covers import search_details, first_matching_cover


def protected(job):
    if job.cover_path and Path(job.cover_path).is_file():
        return True
    if job.kind == "comic":
        return bool(job.pinned_page or job.cover_page != 1)
    return job.cover_mode in {"embedded", "generated", "page"}


def prepare_covers(jobs, emit=None, cancel=None):
    cancel = cancel or threading.Event()
    with cover_limits.scope(cancel) as pauses:
        report = _prepare(jobs, emit, cancel, pauses)
        report["paused"] = list(pauses.values())
        return report


def _prepare(jobs, emit, cancel, pauses):
    emit = emit or (lambda *args: None)
    cancel = cancel or threading.Event()
    results = []
    for index, job in enumerate(jobs, 1):
        if cancel.is_set():
            break
        emit("prepare_current", job.id, index, len(jobs))
        emit(
            "prepare_progress",
            index - 1,
            len(jobs),
            f"搜索封面 {index}/{len(jobs)} · {job.title}",
        )
        row = None
        error = ""
        kept = False
        reason = ""
        diagnostics = []
        choices = []
        page = ""
        try:
            if protected(job):
                kept = True
            elif job.kind == "comic":
                from comic_covers import find
                from comics import ordered_pages

                pages = ordered_pages(job)
                rows = find(job.title, job.author, job=job, pages=pages, online=True)
                if (
                    rows
                    and rows[0].score >= 3
                    and (len(rows) == 1 or rows[0].score > rows[1].score)
                ):
                    row = rows[0]
                    if row.page:
                        page = pages[row.page - 1]
                else:
                    choices = rows
                    reason = "封面待确认" if rows else "没有找到匹配的漫画封面，已保留原图"
            else:
                found = cover_limits.memo(
                    ("novel", job.title, job.author),
                    lambda: search_details(
                        job.title,
                        job.author,
                        progress=lambda text: emit(
                            "prepare_progress",
                            index - 1,
                            len(jobs),
                            f"{index}/{len(jobs)} · {job.title} · {text}",
                        ),
                    ),
                )
                if cancel.is_set():
                    break
                diagnostics = list(found.diagnostics)
                row = first_matching_cover(found.covers, job.title, job.author)
                if not row:
                    reason = "未找到可用的书名/作者匹配封面，暂用文字封面"
                if row:
                    emit(
                        "prepare_progress",
                        index - 1,
                        len(jobs),
                        f"正在应用图片封面 {index}/{len(jobs)} · {job.title}",
                    )
        except Exception as exc:
            error = str(exc)
            reason = "搜索失败：" + error
        if cancel.is_set():
            break
        if pauses:
            diagnostics.extend(pauses.values())
            if "EH" in pauses and job.kind == "comic" and not row and not choices and error:
                reason = error = pauses["EH"]
        result = {
            "choices": choices,
            "page": page,
            "identity": (job.title, job.author),
            "id": job.id,
            "title": job.title,
            "cover": row,
            "kept": kept,
            "error": error,
            "reason": reason,
            "diagnostics": diagnostics,
        }
        results.append(result)
        emit("prepared_cover", result)
        emit("prepare_progress", index, len(jobs), f"已处理封面 {index}/{len(jobs)}")
    return {"requested": len(jobs), "results": results, "stopped": cancel.is_set()}
