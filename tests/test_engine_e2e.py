"""Comprehensive end-to-end verification suite for CapCut_Auto_Engine."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image
import pycapcut as cc

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from cli import main as cli_main
from engine.audio_processor import process_voice_pipeline
from engine.card_generator import generate_infographic_card
from engine.draft_builder import build_draft_from_plan, create_smoke_test_draft
from engine.media_scanner import scan_footage_directory
from engine.safety import (
    SafetyViolationError,
    assert_not_in_protected_dir,
    audit_environment,
    list_backups,
    restore_backup,
)
from engine.style_cloner import clone_style_across_draft
from engine.voice_cloner import split_vietnamese_chunks


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_test_media(raw_dir: Path) -> dict[str, Path]:
    """Generate realistic synthetic test clips (video with silence gap, broll, bgm, ting SFX, SRT)."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    a_roll = raw_dir / "a_roll_speech_with_silence.mp4"
    b_roll = raw_dir / "b_roll_scene.mp4"
    bgm = raw_dir / "bgm_track.wav"
    ting = raw_dir / "sfx_ting.wav"
    srt = raw_dir / "subtitles_vn.srt"

    # A-roll: 6s vertical 9:16 video with 2s tone + 2s dead silence + 2s tone
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=720x1280:rate=30:duration=6",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=520:duration=2",
            "-filter_complex",
            "[1:a][2:a][3:a]concat=n=3:v=0:a=1[aout]",
            "-map",
            "0:v",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(a_roll),
        ],
        capture_output=True,
        check=True,
    )

    # B-roll: 4s clip
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "smptebars=size=720x1280:rate=30:duration=4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(b_roll),
        ],
        capture_output=True,
        check=True,
    )

    # BGM: 10s gentle tone
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=10",
            "-ar",
            "48000",
            str(bgm),
        ],
        capture_output=True,
        check=True,
    )

    # SFX 'ting': 0.5s high chime
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1320:duration=0.5",
            "-ar",
            "48000",
            str(ting),
        ],
        capture_output=True,
        check=True,
    )

    srt.write_text(
        "1\n00:00:00,200 --> 00:00:02,000\nXin chào mọi người, mình đang test CapCut PC!\n\n"
        "2\n00:00:02,200 --> 00:00:04,200\nAI lo 80% việc chân tay, bạn giữ trọn cảm xúc.\n",
        encoding="utf-8",
    )

    return {"a_roll": a_roll, "b_roll": b_roll, "bgm": bgm, "ting": ting, "srt": srt}


def _make_mock_capcut_drafts(drafts_dir: Path) -> None:
    """Create a realistic CapCut Drafts directory with template_chuan and root_meta_info.json."""
    drafts_dir.mkdir(parents=True, exist_ok=True)
    df = cc.DraftFolder(str(drafts_dir))
    tpl = df.create_draft("template_chuan", 1080, 1920, fps=30, allow_replace=True)
    tpl.save()

    root_meta = {
        "all_draft_store": [
            {
                "draft_name": "template_chuan",
                "draft_fold_path": str((drafts_dir / "template_chuan").resolve()),
                "draft_json_file": str(
                    (drafts_dir / "template_chuan" / "draft_content.json").resolve()
                ),
                "draft_root_path": str(drafts_dir.resolve()),
                "tm_duration": 0,
            }
        ]
    }
    (drafts_dir / "root_meta_info.json").write_text(
        json.dumps(root_meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


class CapCutAutoEngineE2ETest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.raw_dir = self.base / "Raw_Footage"
        self.work_dir = self.base / "Workspace"
        self.drafts_dir = self.base / "CapCut Drafts"

        self.media = _make_test_media(self.raw_dir)
        _make_mock_capcut_drafts(self.drafts_dir)
        self.orig_hashes = {k: _sha256(p) for k, p in self.media.items()}

    def tearDown(self) -> None:
        # Verify raw footage was NEVER touched or modified across the entire test
        for key, path in self.media.items():
            self.assertTrue(path.exists(), f"File gốc bị xóa: {path}")
            self.assertEqual(
                _sha256(path),
                self.orig_hashes[key],
                f"File gốc bị sửa đổi: {path}",
            )
        self._tmp.cleanup()

    def test_01_environment_and_safety_guards(self) -> None:
        info = audit_environment()
        self.assertTrue(info["ffmpeg"])
        self.assertEqual(info["packages"]["pycapcut"], "0.0.4")
        self.assertEqual(info["forbidden_ui_modules_loaded"], [])

        with self.assertRaises(SafetyViolationError):
            assert_not_in_protected_dir(self.raw_dir / "sub" / "bad.json", [self.raw_dir])

    def test_02_scan_footage_and_thumbnail_recommendations(self) -> None:
        manifest = scan_footage_directory(
            self.raw_dir, self.work_dir / "scan_out", samples_per_video=3
        )
        self.assertEqual(manifest["videos"], 2)
        self.assertEqual(manifest["audios"], 2)
        self.assertTrue(Path(manifest["contact_sheet"]).exists())
        self.assertGreaterEqual(len(manifest["recommended_thumbnails"]), 3)
        self.assertTrue(Path(manifest["manifest_path"]).exists())

        # Must reject writing preview output inside raw footage dir
        with self.assertRaises(ValueError):
            scan_footage_directory(self.raw_dir, self.raw_dir / "inside_bad")

    def test_03_audio_silence_trim_and_lufs(self) -> None:
        report = process_voice_pipeline(
            self.media["a_roll"],
            self.work_dir / "audio_out",
            trim_silence=True,
            target_lufs=-15.5,
        )
        self.assertTrue(Path(report["final_voice_wav"]).exists())
        sil = report["silence_report"]
        self.assertIsNotNone(sil)
        # 2s dead silence in the middle should be trimmed (saved >= 1.2s after padding)
        self.assertGreater(sil["saved_sec"], 1.2)
        self.assertEqual(report["normalized_report"]["target_lufs"], -15.5)

    def test_04_infographic_card_png(self) -> None:
        out_png = generate_infographic_card(
            self.work_dir / "cards" / "demo_card.png",
            title="Kết nối AntiGravity với CapCut PC",
            badge="HƯỚNG DẪN A-Z",
            stat_value="-75% thời gian",
            bullets=["100% offline JSON cục bộ", "Sao lưu tự động root_meta_info.json"],
            theme="warm_editorial",
        )
        self.assertTrue(out_png.exists())
        with Image.open(out_png) as im:
            self.assertEqual(im.mode, "RGBA")
            self.assertEqual(im.width, 920)
            self.assertGreater(im.height, 200)

    def test_05_smoke_test_10s_from_template(self) -> None:
        res = create_smoke_test_draft(
            drafts_root=self.drafts_dir,
            sample_video=self.media["a_roll"],
            draft_name="Test_KetNoi_10s",
            template_name="template_chuan",
        )
        self.assertEqual(res["mode"], "template:template_chuan")
        self.assertTrue(res["root_meta_updated"])
        self.assertGreaterEqual(res["meta_sync"]["registered_media_count"], 1)

        # Verify CapCut 9.x draft_meta_info.json was populated
        meta = json.loads(
            (self.drafts_dir / "Test_KetNoi_10s" / "draft_meta_info.json").read_text(
                encoding="utf-8"
            )
        )
        group0 = next(g for g in meta["draft_materials"] if g["type"] == 0)
        paths = [item["file_Path"] for item in group0["value"]]
        self.assertIn(str(self.media["a_roll"].resolve()), paths)

        # Verify root_meta_info.json contains the new draft
        root_meta = json.loads(
            (self.drafts_dir / "root_meta_info.json").read_text(encoding="utf-8")
        )
        names = [d["draft_name"] for d in root_meta["all_draft_store"]]
        self.assertIn("Test_KetNoi_10s", names)

    def test_06_full_build_clone_style_0030_and_backup_restore(self) -> None:
        plan = {
            "capcut_drafts_dir": str(self.drafts_dir),
            "template_name": "template_chuan",
            "draft_name": "Vlog_Demo_v1",
            "width": 1080,
            "height": 1920,
            "fps": 30,
            "protected_footage_dirs": [str(self.raw_dir)],
            "generated_assets_dir": str(self.work_dir / "plan_cards"),
            "main_video_clips": [
                {
                    "path": str(self.media["a_roll"]),
                    "auto_trim_silence": True,
                }
            ],
            "broll_clips": [
                {
                    "path": str(self.media["b_roll"]),
                    "timeline_start": 1.0,
                    "duration": 2.0,
                    "volume": 0.0,
                }
            ],
            "infographic_cards": [
                {
                    "title": "Thẻ minh họa PNG tự động",
                    "badge": "STEP 4",
                    "bullets": ["Rõ nét tiếng Việt", "Nền trong suốt"],
                    "timeline_start": 0.5,
                    "duration": 2.5,
                }
            ],
            "bgm_clips": [
                {
                    "path": str(self.media["bgm"]),
                    "timeline_start": 0.0,
                    "volume_db": -20.0,
                }
            ],
            # Put a paired 'ting' SFX right at 00:30 alongside our hand-edited sample text!
            "sfx_clips": [
                {
                    "path": str(self.media["ting"]),
                    "timeline_start": 30.0,
                }
            ],
            "subtitles_srt": {
                "path": str(self.media["srt"]),
                "track_name": "Subtitles_VN",
            },
            "text_segments": [
                {
                    "text": "Đoạn chữ thường ở giây 10",
                    "timeline_start": 10.0,
                    "duration": 3.0,
                    "size": 6.0,
                    "color": "#FFFFFF",
                },
                {
                    "text": "Đoạn mẫu cực đẹp ở 00:30",
                    "timeline_start": 30.0,
                    "duration": 3.5,
                    "size": 12.0,
                    "bold": True,
                    "color": "#FACC15",
                    "bg_color": "#7C2D12",
                    "bg_alpha": 0.92,
                    "y": -0.42,
                },
            ],
        }
        plan_file = self.work_dir / "edit_plan.json"
        plan_file.parent.mkdir(parents=True, exist_ok=True)
        plan_file.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

        build_res = build_draft_from_plan(plan_file)
        self.assertEqual(build_res["mode"], "template:template_chuan")
        self.assertEqual(len(build_res["generated_cards"]), 1)

        draft_content_path = self.drafts_dir / "Vlog_Demo_v1" / "draft_content.json"
        before_clone_content = draft_content_path.read_text(encoding="utf-8")

        # Mode 1: Clone style from 00:30 onto all existing text segments + clone paired SFX!
        preset_path = self.work_dir / "style_0030.json"
        clone_res = clone_style_across_draft(
            drafts_root=self.drafts_dir,
            draft_name="Vlog_Demo_v1",
            sample_at="00:30",
            target_track_name="Text_Callouts",
            clone_paired_sfx=True,
            preset_out=preset_path,
        )
        self.assertTrue(preset_path.exists())
        self.assertTrue(clone_res["paired_sfx_detected"])
        self.assertEqual(clone_res["updated_text_segments"], 1)
        self.assertEqual(clone_res["sfx_cloned_count"], 1)

        # Verify the segment at 10s now carries the 00:30 yellow color & background & y=-0.42!
        updated_doc = json.loads(draft_content_path.read_text(encoding="utf-8"))
        callouts_track = next(
            t for t in updated_doc["tracks"] if t.get("name") == "Text_Callouts"
        )
        seg_10s = next(
            s for s in callouts_track["segments"] if s["target_timerange"]["start"] == 10_000_000
        )
        self.assertAlmostEqual(seg_10s["clip"]["transform"]["y"], -0.42, places=2)
        mat_10s = next(
            m for m in updated_doc["materials"]["texts"] if m["id"] == seg_10s["material_id"]
        )
        self.assertEqual(mat_10s["background_color"], "#7C2D12")
        parsed_10s = json.loads(mat_10s["content"])
        self.assertEqual(parsed_10s["text"], "Đoạn chữ thường ở giây 10")
        self.assertEqual(parsed_10s["styles"][0]["size"], 12.0)

        # Verify paired SFX was cloned at 10s onto Cloned_Style_SFX track
        sfx_track = next(
            t for t in updated_doc["tracks"] if t.get("name") == "Cloned_Style_SFX"
        )
        self.assertEqual(len(sfx_track["segments"]), 1)
        self.assertEqual(sfx_track["segments"][0]["target_timerange"]["start"], 10_000_000)

        # Mode 2: Insert brand-new cues at 00:45 and 01:00 with the same 00:30 style + ting SFX
        cues_res = clone_style_across_draft(
            drafts_root=self.drafts_dir,
            draft_name="Vlog_Demo_v1",
            sample_at="00:30",
            cues=[
                {"start": "00:45", "duration": 3.0, "text": "Mốc 00:45 tự động nhân bản!"},
                {"start": "01:00", "duration": 3.0, "text": "Mốc 01:00 kèm tiếng ting!"},
            ],
            clone_paired_sfx=True,
        )
        self.assertEqual(cues_res["updated_text_segments"], 2)
        self.assertEqual(cues_res["sfx_cloned_count"], 2)

        # Verify Backup & Restore brings Vlog_Demo_v1 right back to pre-clone state!
        backups = list_backups(self.drafts_dir)
        self.assertGreaterEqual(len(backups), 3)
        restore_res = restore_backup(Path(clone_res["backup_dir"]))
        self.assertTrue(restore_res["restored_draft"])
        self.assertTrue(restore_res["restored_root_meta"])
        self.assertEqual(
            draft_content_path.read_text(encoding="utf-8"), before_clone_content
        )

    def test_07_vietnamese_tts_chunking_and_cli_check(self) -> None:
        sample = (
            "Thực ra mình dùng cả hai cách, nhưng với các clip quay đời sống chia sẻ vlog "
            "hoặc phỏng vấn cần cảm xúc tự nhiên, đi qua CapCut PC có bốn lợi thế cực kỳ lớn "
            "giúp bạn tiết kiệm hàng giờ đồng hồ mỗi tuần mà vẫn giữ trọn chất riêng của mình."
        )
        chunks = split_vietnamese_chunks(sample, min_words=15, max_words=30)
        self.assertGreaterEqual(len(chunks), 2)
        for ch in chunks:
            self.assertLessEqual(len(ch.split()), 30)

        rc = cli_main(["check"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
