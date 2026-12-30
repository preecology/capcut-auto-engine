#!/usr/bin/env python3
"""CapCut_Auto_Engine CLI — Unified offline local JSON engine for AntiGravity x CapCut PC."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from engine.audio_processor import process_voice_pipeline
from engine.card_generator import generate_infographic_card
from engine.draft_builder import build_draft_from_plan, create_smoke_test_draft
from engine.harness_qa import run_harness_qa
from engine.media_scanner import scan_footage_directory
from engine.safety import (
    audit_environment,
    backup_draft_and_root_meta,
    list_backups,
    restore_backup,
)
from engine.style_cloner import clone_style_across_draft
from engine.voice_cloner import split_vietnamese_chunks, synthesize_vietnamese_voice


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="capcut-engine",
        description=(
            "CapCut_Auto_Engine — Kết nối AntiGravity với CapCut PC "
            "(100% offline JSON cục bộ, tự backup, không điều khiển chuột/màn hình)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. check
    sub.add_parser("check", help="Kiểm tra môi trường Python, .venv, gói cài đặt, FFmpeg và trạng thái CapCut PC")

    # 2. test-10s (Bước 3)
    p_test = sub.add_parser("test-10s", help="Bước 3: Tạo dự án test 10 giây từ template_chuan (1 clip + 1 dòng phụ đề)")
    p_test.add_argument("--drafts-dir", required=True, type=Path, help="Đường dẫn thư mục CapCut Drafts")
    p_test.add_argument("--video", required=True, type=Path, help="Đường dẫn 1 clip gốc để test")
    p_test.add_argument("--name", default="Test_KetNoi_10s", help="Tên dự án test")
    p_test.add_argument("--template", default="template_chuan", help="Tên dự án mẫu (mặc định: template_chuan)")
    p_test.add_argument("--subtitle", default="Kết nối AntiGravity x CapCut PC thành công!", help="Nội dung phụ đề test")
    p_test.add_argument("--duration", type=float, default=10.0, help="Độ dài clip test (giây)")
    p_test.add_argument("--width", type=int, default=1080)
    p_test.add_argument("--height", type=int, default=1920)
    p_test.add_argument("--fps", type=int, default=30)

    # 3. scan (Quét footage + gợi ý Thumbnail)
    p_scan = sub.add_parser("scan", help="Quét footage gốc (read-only), trích preview frames & gợi ý Thumbnail")
    p_scan.add_argument("--footage-dir", required=True, type=Path, help="Thư mục chứa footage thô")
    p_scan.add_argument("--out-dir", required=True, type=Path, help="Thư mục xuất preview + manifest (phải nằm ngoài footage gốc)")
    p_scan.add_argument("--samples", type=int, default=4, help="Số khung hình trích trên mỗi video")

    # 4. audio (Cắt khoảng lặng + chuẩn hóa -15.5 LUFS)
    p_audio = sub.add_parser("audio", help="Tách âm thanh, cắt khoảng lặng & chuẩn hóa -15.5 LUFS (không đụng file gốc)")
    p_audio.add_argument("--input", required=True, type=Path, help="File video hoặc audio gốc")
    p_audio.add_argument("--out-dir", required=True, type=Path, help="Thư mục lưu file âm thanh đã xử lý")
    p_audio.add_argument("--no-trim", action="store_true", help="Bỏ qua bước cắt khoảng lặng, chỉ chuẩn hóa âm lượng")
    p_audio.add_argument("--lufs", type=float, default=-15.5, help="Mức LUFS mục tiêu (mặc định: -15.5)")
    p_audio.add_argument("--silence-db", type=float, default=-35.0, help="Ngưỡng dB coi là khoảng lặng")
    p_audio.add_argument("--min-silence", type=float, default=0.45, help="Độ dài khoảng lặng tối thiểu để cắt (giây)")

    # 5. card (Vẽ thẻ chữ Infographic PNG trong suốt)
    p_card = sub.add_parser("card", help="Vẽ thẻ chữ Infographic PNG nền trong suốt")
    p_card.add_argument("--out", required=True, type=Path, help="Đường dẫn file PNG đầu ra")
    p_card.add_argument("--title", required=True, help="Tiêu đề thẻ chữ")
    p_card.add_argument("--bullet", action="append", default=[], help="Ý gạch đầu dòng (có thể truyền nhiều lần)")
    p_card.add_argument("--badge", default=None, help="Nhãn nhỏ góc trên (VD: MẸO HAY)")
    p_card.add_argument("--stat", default=None, help="Con số nổi bật (VD: -75% thời gian)")
    p_card.add_argument("--theme", choices=["dark_glass", "warm_editorial", "clean_light"], default="dark_glass")
    p_card.add_argument("--width", type=int, default=920)

    # 6. build (Dựng dự án từ edit_plan.json)
    p_build = sub.add_parser("build", help="Dựng dự án CapCut PC hoàn chỉnh từ file edit_plan.json")
    p_build.add_argument("--plan", required=True, type=Path, help="Đường dẫn file edit_plan.json")
    p_build.add_argument("--no-replace", action="store_true", help="Không ghi đè nếu tên dự án đã tồn tại")

    # 7. clone-style (Mẹo làm mẫu ở 00:30 rồi nhân bản)
    p_clone = sub.add_parser("clone-style", help="Mẹo 'Làm mẫu ở 00:30': đọc style đoạn mẫu (+ SFX) rồi nhân bản sang các mốc khác")
    p_clone.add_argument("--drafts-dir", required=True, type=Path, help="Thư mục CapCut Drafts")
    p_clone.add_argument("--draft", required=True, help="Tên dự án CapCut cần nhân bản style")
    p_clone.add_argument("--sample-at", required=True, help="Mốc thời gian đoạn mẫu (VD: 00:30 hoặc 30.0)")
    p_clone.add_argument("--source-track", default=None, help="Tên track chứa đoạn mẫu (tùy chọn)")
    p_clone.add_argument("--target-track", default=None, help="Tên track đích cần áp style (tùy chọn)")
    p_clone.add_argument("--cues-json", type=Path, default=None, help="File JSON danh sách mốc mới [{\"start\":\"00:45\",\"duration\":3,\"text\":\"...\"}]")
    p_clone.add_argument("--no-sfx", action="store_true", help="Không nhân bản âm thanh SFX (ting) đi kèm đoạn mẫu")
    p_clone.add_argument("--save-preset", type=Path, default=None, help="Lưu file style_preset.json để tái sử dụng")

    # 8. tts (Tùy chọn VieNeu-TTS offline)
    p_tts = sub.add_parser("tts", help="Tùy chọn: Tạo giọng đọc tiếng Việt offline bằng VieNeu-TTS (tự chia câu 15-30 từ)")
    p_tts.add_argument("--text-file", type=Path, help="File văn bản kịch bản UTF-8")
    p_tts.add_argument("--text", help="Chuỗi văn bản trực tiếp")
    p_tts.add_argument("--out", required=True, type=Path, help="Đường dẫn file WAV đầu ra")
    p_tts.add_argument("--ref-audio", type=Path, default=None, help="File giọng mẫu 3-8 giây để clone")
    p_tts.add_argument("--ref-text", default=None, help="Nội dung tương ứng file giọng mẫu")
    p_tts.add_argument("--voice-id", default=None, help="ID giọng preset có sẵn trong VieNeu")
    p_tts.add_argument("--dry-run-chunks", action="store_true", help="Chỉ xem trước cách chia câu 15-30 từ mà không chạy model")

    # 9. backup / backups / restore
    p_bak = sub.add_parser("backup", help="Sao lưu thủ công thư mục dự án và root_meta_info.json")
    p_bak.add_argument("--drafts-dir", required=True, type=Path)
    p_bak.add_argument("--draft", default=None, help="Tên dự án cần sao lưu (bỏ trống để chỉ backup root_meta_info.json)")

    p_baks = sub.add_parser("backups", help="Liệt kê các bản sao lưu hiện có")
    p_baks.add_argument("--drafts-dir", required=True, type=Path)

    p_res = sub.add_parser("restore", help="Khôi phục dự án + root_meta_info.json từ bản sao lưu")
    p_res.add_argument("--backup-dir", required=True, type=Path, help="Đường dẫn thư mục backup cụ thể")
    p_res.add_argument("--skip-root-meta", action="store_true", help="Chỉ khôi phục thư mục dự án, giữ nguyên root_meta_info.json")

    # 10. qa (Harness Gatekeeper — Code before Model)
    p_qa = sub.add_parser("qa", help="Chạy Harness QA tự động (fact grounding, visual diversity, caption pace, safe zone 9:16, LUFS)")
    p_qa.add_argument("--plan", type=Path, default=None, help="Đường dẫn edit_plan.json")
    p_qa.add_argument("--facts", type=Path, default=None, help="Đường dẫn facts.json (chống bịa số liệu)")
    p_qa.add_argument("--script", type=Path, default=None, help="File kịch bản văn bản UTF-8")
    p_qa.add_argument("--srt", type=Path, default=None, help="File phụ đề SRT")
    p_qa.add_argument("--media", type=Path, default=None, help="File video/audio đã xuất để đo ffprobe + LUFS")
    p_qa.add_argument("--max-static-ratio", type=float, default=0.20, help="Tỷ lệ cảnh tĩnh icon+chữ tối đa (mặc định: 0.20)")
    p_qa.add_argument("--max-cps", type=float, default=20.0, help="Tốc độ đọc phụ đề tối đa (ký tự/giây)")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "check":
        _print_json(audit_environment())
        return 0

    if args.command == "test-10s":
        res = create_smoke_test_draft(
            drafts_root=args.drafts_dir,
            sample_video=args.video,
            draft_name=args.name,
            template_name=args.template,
            subtitle_text=args.subtitle,
            duration_sec=args.duration,
            width=args.width,
            height=args.height,
            fps=args.fps,
        )
        _print_json(res)
        return 0

    if args.command == "scan":
        res = scan_footage_directory(
            footage_dir=args.footage_dir,
            workspace_output_dir=args.out_dir,
            samples_per_video=args.samples,
        )
        _print_json(res)
        return 0

    if args.command == "audio":
        res = process_voice_pipeline(
            input_media=args.input,
            workspace_dir=args.out_dir,
            trim_silence=not args.no_trim,
            target_lufs=args.lufs,
            noise_threshold_db=args.silence_db,
            min_silence_duration=args.min_silence,
        )
        _print_json(res)
        return 0

    if args.command == "card":
        out = generate_infographic_card(
            output_path=args.out,
            title=args.title,
            bullets=args.bullet,
            badge=args.badge,
            stat_value=args.stat,
            width=args.width,
            theme=args.theme,
        )
        _print_json({"card_png": str(out)})
        return 0

    if args.command == "build":
        res = build_draft_from_plan(
            plan_path=args.plan,
            allow_replace=not args.no_replace,
        )
        _print_json(res)
        return 0

    if args.command == "clone-style":
        cues = None
        if args.cues_json:
            cues = json.loads(args.cues_json.read_text(encoding="utf-8"))
        res = clone_style_across_draft(
            drafts_root=args.drafts_dir,
            draft_name=args.draft,
            sample_at=args.sample_at,
            source_track_name=args.source_track,
            target_track_name=args.target_track,
            cues=cues,
            clone_paired_sfx=not args.no_sfx,
            preset_out=args.save_preset,
        )
        _print_json(res)
        return 0

    if args.command == "tts":
        text = args.text or (args.text_file.read_text(encoding="utf-8") if args.text_file else "")
        if args.dry_run_chunks:
            _print_json({"chunks": split_vietnamese_chunks(text)})
            return 0
        res = synthesize_vietnamese_voice(
            text=text,
            output_wav=args.out,
            ref_audio=args.ref_audio,
            ref_text=args.ref_text,
            preset_voice_id=args.voice_id,
        )
        _print_json(res)
        return 0

    if args.command == "backup":
        res = backup_draft_and_root_meta(
            drafts_root=args.drafts_dir, draft_name=args.draft, reason="manual"
        )
        _print_json(res)
        return 0

    if args.command == "backups":
        _print_json(list_backups(drafts_root=args.drafts_dir))
        return 0

    if args.command == "restore":
        res = restore_backup(
            backup_dir=args.backup_dir,
            restore_root_meta=not args.skip_root_meta,
        )
        _print_json(res)
        return 0

    if args.command == "qa":
        res = run_harness_qa(
            plan_path=args.plan,
            facts_path=args.facts,
            script_path=args.script,
            srt_path=args.srt,
            media_path=args.media,
            max_static_ratio=args.max_static_ratio,
            max_cps=args.max_cps,
        )
        _print_json(res)
        return 0 if res["status"] == "PASS" else 1

    parser.error(f"Lệnh không hợp lệ: {args.command}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
