# SPDX-License-Identifier: AGPL-3.0-only
"""Command-line interface for reproducible batches and future integrations."""

import argparse
from pathlib import Path
import sys
from core import new_job
from comics import DEVICES
from encoder_trust import identity
from batch_limits import collect_sources, import_summary
from batch import Options, run_batch


def conversion_progress(event, *values):
    # Desktop callbacks also receive the full parsed book. The CLI only needs counts.
    if event == "progress":
        completed, total = values
        print(f"已处理 {completed}/{total}", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="ZBook 电子书转换器：TXT / Word / PDF / EPUB / MOBI / 漫画 批量转换为 EPUB / MOBI"
    )
    parser.add_argument("inputs", nargs="+", help="文本、文档、图片文件夹或漫画压缩包")
    parser.add_argument("--output", required=True)
    parser.add_argument("--formats", nargs="+", choices=["epub", "mobi"], default=["mobi"])
    parser.add_argument(
        "--auto-cover", action="store_true", help="无本地封面时采用联网首个候选，需自行核对作者"
    )
    parser.add_argument("--converter", default="")
    parser.add_argument("--cover", default="", help="所有输入共用指定封面，仅在明确需要时使用")
    parser.add_argument("--title", default=None, help="仅允许一个输入文件时指定书名")
    parser.add_argument("--author", default=None, help="仅允许一个输入文件时指定作者")
    parser.add_argument(
        "--supplemental-rules", action="store_true", help="为本次转换启用共用章节补充规则"
    )
    parser.add_argument(
        "--chapter-pattern", default="", help="在内置分章基础上为本次转换补充一条正则"
    )
    parser.add_argument(
        "--comic", action="store_true", help="仅导入图片文件夹或 ZIP、RAR、7Z 等漫画压缩包"
    )
    parser.add_argument(
        "--merge-folders",
        action="store_true",
        help="每个所选文件夹合订为一本漫画，子文件夹作为分篇目录",
    )
    parser.add_argument("--direction", choices=["ltr", "rtl"], default="ltr", help="漫画翻页方向")
    parser.add_argument("--cover-page", type=int, default=1, help="漫画封面页，从 1 开始")
    parser.add_argument("--device", choices=tuple(DEVICES), default="leaf5")
    parser.add_argument(
        "--merge-archives", action="store_true", help="所选压缩包按自然顺序合订为一本"
    )
    args = parser.parse_args(argv)
    batch = collect_sources(
        args.inputs,
        comics_only=args.comic or args.merge_folders or args.merge_archives,
        merge_folders=args.merge_folders,
    )
    paths = batch.paths
    if batch.rejected:
        parser.error("小说每批最多 50 本、漫画每批最多 250 本，请拆分文件夹或减少数量")
    if batch.byte_limited or batch.oversized:
        print(import_summary(len(paths), batch), flush=True)
    if args.merge_archives:
        from naming import join_archives

        if args.merge_folders or batch.errors or len(paths) < 2:
            parser.error("请选择至少两个压缩包")
        try:
            merged = join_archives(paths)
        except ValueError as exc:
            parser.error(str(exc))
        paths = paths[:1]
    if (args.title is not None or args.author is not None) and len(paths) != 1:
        parser.error("书名或作者覆盖值只能用于单个输入文件")
    jobs = []
    for p in paths:
        try:
            job = merged if args.merge_archives else new_job(p)
        except Exception as exc:
            batch.errors.append(f"{p}：{exc}")
            continue
        if job.kind == "comic":
            if args.cover:
                parser.error("漫画请用 --cover-page 指定封面页")
            job.merge_folders = args.merge_folders and p.is_dir()
            job.direction = args.direction
            job.device = args.device
            job.cover_page = args.cover_page
        if args.supplemental_rules or args.chapter_pattern:
            from chapter_rules import SUPPLEMENT

            job.rule, job.custom_regex = SUPPLEMENT, args.chapter_pattern
        if args.title is not None:
            job.title = args.title
        if args.author is not None:
            job.author = args.author
        if args.cover:
            job.cover_mode = "image"
            job.cover_path = str(Path(args.cover).resolve())
            job.cover_source = "命令行指定封面"
        jobs.append(job)
    result = run_batch(
        jobs,
        Options(
            args.output,
            tuple(args.formats),
            args.converter,
            args.auto_cover,
            import_errors=batch.errors,
            explicit_encoder=(
                identity(args.converter) if args.converter and "mobi" in args.formats else None
            ),
        ),
        conversion_progress,
    )
    for error in batch.errors:
        print("未导入：", error, file=sys.stderr)
    if batch.errors:
        completed = sum(item["status"] == "完成" for item in result["results"])
        print(f"请求 {result['requested']} 本，完成 {completed} 本，未导入 {len(batch.errors)} 本")
    print("报告：", result["report_path"])
    return (
        0
        if not batch.errors
        and result["results"]
        and all(x["status"] == "完成" for x in result["results"])
        else 1
    )


def run(argv=None):
    try:
        return main(argv)
    except (OSError, ValueError) as exc:
        print(
            f"转换未开始或未完成（{type(exc).__name__}）。请检查输入、编码器和输出目录。",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(run())
