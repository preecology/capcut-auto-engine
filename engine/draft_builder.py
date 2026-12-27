"""Core CapCut PC draft builder using pycapcut==0.0.4 (100% offline local JSON).

Features:
- Template-first workflow (`template_chuan`) via DraftFolder.duplicate_as_template
  for maximum compatibility with the user's installed CapCut PC version.
- 10-second connection smoke test (`create_smoke_test_draft`).
- Full timeline assembly from `edit_plan.json` (A-roll with optional silence-trim cuts,
  B-roll overlay, PNG Infographic cards, voiceover, BGM at -20 dB, SRT & text tracks).
- Post-save synchronization of `draft_meta_info.json` (`draft_materials`) so CapCut 9.x
  recognizes all imported media immediately without relink prompts.
- Safe registration in `root_meta_info.json` (with automatic backup beforehand).
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pycapcut as cc

from .audio_processor import db_to_linear_volume, detect_speech_intervals
from .card_generator import generate_infographic_card
from .safety import (
    assert_capcut_closed,
    assert_not_in_protected_dir,
    backup_draft_and_root_meta,
    enforce_offline_json_only_guard,
)

SEC = 1_000_000


def _sec_to_us(seconds: float) -> int:
    return max(0, int(round(seconds * SEC)))


def _sync_draft_meta_info(draft_dir: Path, draft_name: str, drafts_root: Path) -> dict:
    """Populate draft_meta_info.json -> draft_materials from draft_content.json.

    Fixes CapCut 9.x showing local media as 'file inaccessible / relink' when
    pycapcut leaves draft_materials empty.
    """
    content_path = draft_dir / "draft_content.json"
    meta_path = draft_dir / "draft_meta_info.json"
    if not content_path.exists():
        raise FileNotFoundError(f"Thiếu draft_content.json tại {draft_dir}")

    content = json.loads(content_path.read_text(encoding="utf-8"))
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    else:
        meta = {"draft_materials": [{"type": 0, "value": []}]}

    now_us = int(time.time() * 1_000_000)
    duration_us = int(content.get("duration", 0))

    meta["draft_name"] = draft_name
    meta["draft_fold_path"] = str(draft_dir.resolve())
    meta["draft_root_path"] = str(drafts_root.resolve())
    meta["tm_draft_modified"] = now_us
    if not meta.get("tm_draft_create"):
        meta["tm_draft_create"] = now_us
    meta["tm_duration"] = duration_us
    if not meta.get("draft_id"):
        meta["draft_id"] = str(uuid.uuid4()).upper()

    materials = content.get("materials", {})
    entries: List[dict] = []
    seen_paths = set()

    for v in materials.get("videos", []):
        fpath = v.get("path", "")
        if not fpath or fpath in seen_paths:
            continue
        seen_paths.add(fpath)
        mtype = v.get("type", "video")
        metetype = "photo" if mtype == "photo" else "video"
        entries.append(
            {
                "ai_group_type": "",
                "create_time": int(time.time()),
                "duration": 0 if metetype == "photo" else int(v.get("duration", 5_000_000)),
                "enter_from": 0,
                "extra_info": Path(fpath).name,
                "file_Path": fpath,
                "height": int(v.get("height", 0)),
                "id": v.get("id") or uuid.uuid4().hex,
                "import_time": int(time.time()),
                "import_time_ms": int(time.time() * 1000),
                "item_source": 1,
                "material_color_tag": "",
                "md5": "",
                "metetype": metetype,
                "roughcut_time_range": {"duration": -1, "start": -1},
                "sub_time_range": {"duration": -1, "start": -1},
                "type": 0,
                "width": int(v.get("width", 0)),
            }
        )

    for a in materials.get("audios", []):
        fpath = a.get("path", "")
        if not fpath or fpath in seen_paths:
            continue
        seen_paths.add(fpath)
        entries.append(
            {
                "ai_group_type": "",
                "create_time": int(time.time()),
                "duration": int(a.get("duration", 5_000_000)),
                "enter_from": 0,
                "extra_info": Path(fpath).name,
                "file_Path": fpath,
                "height": 0,
                "id": a.get("id") or uuid.uuid4().hex,
                "import_time": int(time.time()),
                "import_time_ms": int(time.time() * 1000),
                "item_source": 1,
                "material_color_tag": "",
                "md5": "",
                "metetype": "music",
                "roughcut_time_range": {"duration": -1, "start": -1},
                "sub_time_range": {"duration": -1, "start": -1},
                "type": 0,
                "width": 0,
            }
        )

    draft_materials = meta.get("draft_materials")
    if not isinstance(draft_materials, list):
        draft_materials = [{"type": 0, "value": []}]

    group_zero = next((g for g in draft_materials if g.get("type") == 0), None)
    if group_zero is None:
        group_zero = {"type": 0, "value": []}
        draft_materials.insert(0, group_zero)

    # Preserve any pre-existing template entries not duplicated by path
    existing_by_path = {
        item.get("file_Path"): item
        for item in group_zero.get("value", [])
        if isinstance(item, dict) and item.get("file_Path")
    }
    for entry in entries:
        existing_by_path[entry["file_Path"]] = entry
    group_zero["value"] = list(existing_by_path.values())
    meta["draft_materials"] = draft_materials

    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "draft_meta_path": str(meta_path),
        "registered_media_count": len(group_zero["value"]),
        "draft_id": meta["draft_id"],
        "duration_us": duration_us,
    }


def _register_in_root_meta_info(
    drafts_root: Path, draft_dir: Path, draft_name: str, draft_id: str, duration_us: int
) -> bool:
    """Safely add or update the draft entry inside CapCut's root_meta_info.json if it exists."""
    root_meta_path = drafts_root / "root_meta_info.json"
    if not root_meta_path.exists():
        return False

    data = json.loads(root_meta_path.read_text(encoding="utf-8"))
    store = data.get("all_draft_store")
    if not isinstance(store, list):
        return False

    now_us = int(time.time() * 1_000_000)
    fold_str = str(draft_dir.resolve())
    json_str = str((draft_dir / "draft_content.json").resolve())
    meta_str = str((draft_dir / "draft_meta_info.json").resolve())

    existing = next(
        (
            item
            for item in store
            if item.get("draft_name") == draft_name
            or item.get("draft_fold_path") == fold_str
        ),
        None,
    )

    if existing is not None:
        existing["draft_name"] = draft_name
        existing["draft_fold_path"] = fold_str
        existing["draft_json_file"] = json_str
        existing["draft_root_path"] = str(drafts_root.resolve())
        existing["tm_draft_modified"] = now_us
        existing["tm_duration"] = duration_us
    else:
        store.insert(
            0,
            {
                "draft_cloud_last_action_download": False,
                "draft_cloud_purchase_info": "",
                "draft_cloud_template_id": "",
                "draft_cloud_tutorial_info": "",
                "draft_cloud_videocut_purchase_info": "",
                "draft_cover": "",
                "draft_fold_path": fold_str,
                "draft_id": draft_id,
                "draft_is_ai_shorts": False,
                "draft_is_invisible": False,
                "draft_json_file": json_str,
                "draft_name": draft_name,
                "draft_new_version": "",
                "draft_root_path": str(drafts_root.resolve()),
                "draft_timeline_materials_size": 0,
                "draft_type": "",
                "tm_draft_cloud_completed": "",
                "tm_draft_cloud_modified": 0,
                "tm_draft_create": now_us,
                "tm_draft_modified": now_us,
                "tm_draft_removed": 0,
                "tm_duration": duration_us,
                "draft_meta_info_file": meta_str,
            },
        )

    data["all_draft_store"] = store
    root_meta_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return True


def _open_or_clone_script(
    drafts_root: Path,
    draft_name: str,
    template_name: Optional[str],
    width: int,
    height: int,
    fps: int,
    allow_replace: bool,
) -> Tuple[cc.ScriptFile, str]:
    """Duplicate `template_chuan` when available; otherwise create a clean draft."""
    folder = cc.DraftFolder(str(drafts_root.resolve()))
    if template_name and folder.has_draft(template_name):
        script = folder.duplicate_as_template(
            template_name, draft_name, allow_replace=allow_replace
        )
        # Ensure canvas matches requested resolution if user specified custom overrides
        script.width = width
        script.height = height
        return script, f"template:{template_name}"

    script = folder.create_draft(
        draft_name, width, height, fps=fps, allow_replace=allow_replace
    )
    return script, "fresh_draft"


def create_smoke_test_draft(
    drafts_root: Path,
    sample_video: Path,
    draft_name: str = "Test_KetNoi_10s",
    template_name: Optional[str] = "template_chuan",
    subtitle_text: str = "Kết nối AntiGravity x CapCut PC thành công!",
    duration_sec: float = 10.0,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    allow_replace: bool = True,
    allow_if_running: bool = False,
) -> dict:
    """Step 3 verification: clone `template_chuan`, insert a 10s clip + 1 Vietnamese subtitle."""
    enforce_offline_json_only_guard()
    assert_capcut_closed(allow_if_running=allow_if_running)

    drafts = drafts_root.resolve()
    video_path = sample_video.resolve()
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy clip test: {video_path}")

    backup = backup_draft_and_root_meta(drafts, draft_name=draft_name, reason="smoke_test")
    script, mode = _open_or_clone_script(
        drafts,
        draft_name=draft_name,
        template_name=template_name,
        width=width,
        height=height,
        fps=fps,
        allow_replace=allow_replace,
    )

    v_mat = cc.VideoMaterial(str(video_path))
    actual_dur_us = min(_sec_to_us(duration_sec), v_mat.duration)
    if actual_dur_us <= 0:
        actual_dur_us = _sec_to_us(duration_sec)

    script.add_track(cc.TrackType.video, "video_main")
    script.add_track(cc.TrackType.text, "sub_test")

    v_seg = cc.VideoSegment(
        v_mat,
        cc.Timerange(0, actual_dur_us),
        source_timerange=cc.Timerange(0, actual_dur_us),
    )
    script.add_segment(v_seg, "video_main")

    t_seg = cc.TextSegment(
        subtitle_text,
        cc.Timerange(0, min(actual_dur_us, _sec_to_us(5.0))),
        style=cc.TextStyle(size=8.5, bold=True, color=(1.0, 1.0, 1.0), auto_wrapping=True),
        border=cc.TextBorder(color=(0.0, 0.0, 0.0), width=35.0),
        background=cc.TextBackground(color="#0F172A", alpha=0.78, round_radius=0.18),
        clip_settings=cc.ClipSettings(transform_y=-0.68),
    )
    script.add_segment(t_seg, "sub_test")
    script.save()

    draft_dir = drafts / draft_name
    meta_sync = _sync_draft_meta_info(draft_dir, draft_name, drafts)
    root_updated = _register_in_root_meta_info(
        drafts, draft_dir, draft_name, meta_sync["draft_id"], meta_sync["duration_us"]
    )

    return {
        "draft_name": draft_name,
        "draft_dir": str(draft_dir),
        "mode": mode,
        "duration_sec": round(actual_dur_us / SEC, 2),
        "backup_dir": backup["backup_dir"],
        "meta_sync": meta_sync,
        "root_meta_updated": root_updated,
    }


def _hex_to_rgb_tuple(hex_color: str) -> Tuple[float, float, float]:
    s = hex_color.strip().lstrip("#")
    if len(s) != 6:
        return (1.0, 1.0, 1.0)
    return (
        int(s[0:2], 16) / 255.0,
        int(s[2:4], 16) / 255.0,
        int(s[4:6], 16) / 255.0,
    )


def build_draft_from_plan(
    plan_path: Path,
    allow_replace: bool = True,
    allow_if_running: bool = False,
) -> dict:
    """Build a complete multi-track CapCut PC draft from an `edit_plan.json` specification."""
    enforce_offline_json_only_guard()
    assert_capcut_closed(allow_if_running=allow_if_running)

    plan_file = plan_path.resolve()
    plan: Dict[str, Any] = json.loads(plan_file.read_text(encoding="utf-8"))

    drafts_root = Path(plan["capcut_drafts_dir"]).resolve()
    draft_name = str(plan["draft_name"])
    template_name = plan.get("template_name", "template_chuan")
    width = int(plan.get("width", 1080))
    height = int(plan.get("height", 1920))
    fps = int(plan.get("fps", 30))

    protected_dirs = [Path(p) for p in plan.get("protected_footage_dirs", [])]
    draft_dir = drafts_root / draft_name
    assert_not_in_protected_dir(draft_dir, protected_dirs)

    # Always backup root_meta_info.json + existing draft before any write
    backup = backup_draft_and_root_meta(
        drafts_root, draft_name=draft_name, reason="build_plan"
    )

    script, mode = _open_or_clone_script(
        drafts_root,
        draft_name=draft_name,
        template_name=template_name,
        width=width,
        height=height,
        fps=fps,
        allow_replace=allow_replace,
    )

    # 1. Main Video Track (A-roll, with optional automatic silence-cut intervals)
    main_clips = plan.get("main_video_clips", [])
    timeline_cursor_us = 0
    if main_clips:
        script.add_track(cc.TrackType.video, "A_Roll_Main", relative_index=0)
        for clip_cfg in main_clips:
            v_path = Path(clip_cfg["path"]).resolve()
            v_mat = cc.VideoMaterial(str(v_path))
            volume = float(clip_cfg.get("volume", 1.0))
            speed = clip_cfg.get("speed")

            if clip_cfg.get("auto_trim_silence"):
                intervals, _ = detect_speech_intervals(
                    v_path,
                    noise_threshold_db=float(clip_cfg.get("silence_db", -35.0)),
                    min_silence_duration=float(clip_cfg.get("min_silence_sec", 0.45)),
                    padding_sec=float(clip_cfg.get("padding_sec", 0.12)),
                )
                for seg_iv in intervals:
                    src_start = _sec_to_us(seg_iv.start)
                    src_dur = _sec_to_us(seg_iv.duration)
                    if src_dur <= 0:
                        continue
                    v_seg = cc.VideoSegment(
                        v_mat,
                        cc.Timerange(timeline_cursor_us, src_dur),
                        source_timerange=cc.Timerange(src_start, src_dur),
                        volume=volume,
                        speed=speed,
                    )
                    script.add_segment(v_seg, "A_Roll_Main")
                    timeline_cursor_us += src_dur
            else:
                src_start = _sec_to_us(float(clip_cfg.get("source_start", 0.0)))
                if "duration" in clip_cfg and clip_cfg["duration"] is not None:
                    src_dur = _sec_to_us(float(clip_cfg["duration"]))
                else:
                    src_dur = max(0, v_mat.duration - src_start)
                if src_dur <= 0:
                    continue
                target_start = (
                    _sec_to_us(float(clip_cfg["timeline_start"]))
                    if "timeline_start" in clip_cfg
                    else timeline_cursor_us
                )
                v_seg = cc.VideoSegment(
                    v_mat,
                    cc.Timerange(target_start, src_dur),
                    source_timerange=cc.Timerange(src_start, src_dur),
                    volume=volume,
                    speed=speed,
                )
                script.add_segment(v_seg, "A_Roll_Main")
                timeline_cursor_us = max(timeline_cursor_us, target_start + src_dur)

    # 2. B-Roll Overlay Track
    brolls = plan.get("broll_clips", [])
    if brolls:
        script.add_track(cc.TrackType.video, "B_Roll_Overlay", relative_index=1)
        for br in brolls:
            b_mat = cc.VideoMaterial(str(Path(br["path"]).resolve()))
            src_start = _sec_to_us(float(br.get("source_start", 0.0)))
            dur = _sec_to_us(float(br.get("duration", b_mat.duration / SEC)))
            t_start = _sec_to_us(float(br["timeline_start"]))
            clip_set = cc.ClipSettings(
                alpha=float(br.get("alpha", 1.0)),
                scale_x=float(br.get("scale", 1.0)),
                scale_y=float(br.get("scale", 1.0)),
                transform_x=float(br.get("x", 0.0)),
                transform_y=float(br.get("y", 0.0)),
            )
            seg = cc.VideoSegment(
                b_mat,
                cc.Timerange(t_start, dur),
                source_timerange=cc.Timerange(src_start, dur),
                volume=float(br.get("volume", 0.0)),
                clip_settings=clip_set,
            )
            script.add_segment(seg, "B_Roll_Overlay")

    # 3. Infographic PNG Cards Track (generated dynamically or pre-rendered PNGs)
    cards = plan.get("infographic_cards", [])
    generated_cards: List[str] = []
    if cards:
        cards_dir = Path(
            plan.get("generated_assets_dir") or (plan_file.parent / "_generated_cards")
        ).resolve()
        assert_not_in_protected_dir(cards_dir, protected_dirs)
        cards_dir.mkdir(parents=True, exist_ok=True)

        script.add_track(cc.TrackType.video, "Infographic_Cards", relative_index=2)
        for idx, card in enumerate(cards, start=1):
            if card.get("image_path"):
                card_png = Path(card["image_path"]).resolve()
            else:
                card_png = generate_infographic_card(
                    output_path=cards_dir / f"card_{idx:02d}.png",
                    title=str(card["title"]),
                    bullets=card.get("bullets"),
                    badge=card.get("badge"),
                    stat_value=card.get("stat_value"),
                    width=int(card.get("width", 920)),
                    theme=str(card.get("theme", "dark_glass")),
                )
                generated_cards.append(str(card_png))

            img_mat = cc.VideoMaterial(str(card_png))
            t_start = _sec_to_us(float(card["timeline_start"]))
            dur = _sec_to_us(float(card.get("duration", 4.0)))
            clip_set = cc.ClipSettings(
                scale_x=float(card.get("scale", 0.85)),
                scale_y=float(card.get("scale", 0.85)),
                transform_x=float(card.get("x", 0.0)),
                transform_y=float(card.get("y", 0.25)),
            )
            seg = cc.VideoSegment(
                img_mat,
                cc.Timerange(t_start, dur),
                clip_settings=clip_set,
            )
            script.add_segment(seg, "Infographic_Cards")

    # 4. Voiceover Track (typically pre-normalized to -15.5 LUFS)
    voiceovers = plan.get("voiceover_clips", [])
    if voiceovers:
        script.add_track(cc.TrackType.audio, "Voiceover_Main", relative_index=0)
        v_cursor = 0
        for vo in voiceovers:
            a_mat = cc.AudioMaterial(str(Path(vo["path"]).resolve()))
            src_start = _sec_to_us(float(vo.get("source_start", 0.0)))
            dur = (
                _sec_to_us(float(vo["duration"]))
                if vo.get("duration") is not None
                else max(0, a_mat.duration - src_start)
            )
            t_start = (
                _sec_to_us(float(vo["timeline_start"]))
                if "timeline_start" in vo
                else v_cursor
            )
            seg = cc.AudioSegment(
                a_mat,
                cc.Timerange(t_start, dur),
                source_timerange=cc.Timerange(src_start, dur),
                volume=float(vo.get("volume", 1.0)),
            )
            script.add_segment(seg, "Voiceover_Main")
            v_cursor = max(v_cursor, t_start + dur)

    # 5. Background Music (BGM) Track — default -20 dB (~0.10 linear gain)
    bgm_list = plan.get("bgm_clips", [])
    if bgm_list:
        script.add_track(cc.TrackType.audio, "BGM_Music", relative_index=1)
        for bgm in bgm_list:
            b_mat = cc.AudioMaterial(str(Path(bgm["path"]).resolve()))
            vol_db = float(bgm.get("volume_db", -20.0))
            linear_vol = db_to_linear_volume(vol_db)
            t_start = _sec_to_us(float(bgm.get("timeline_start", 0.0)))
            src_start = _sec_to_us(float(bgm.get("source_start", 0.0)))
            target_dur = (
                _sec_to_us(float(bgm["duration"]))
                if bgm.get("duration") is not None
                else min(b_mat.duration - src_start, max(timeline_cursor_us, b_mat.duration))
            )
            if target_dur <= 0:
                continue
            seg = cc.AudioSegment(
                b_mat,
                cc.Timerange(t_start, target_dur),
                source_timerange=cc.Timerange(src_start, target_dur),
                volume=linear_vol,
            )
            fade_in = float(bgm.get("fade_in_sec", 0.5))
            fade_out = float(bgm.get("fade_out_sec", 1.2))
            if fade_in > 0 or fade_out > 0:
                seg.add_fade(f"{fade_in}s", f"{fade_out}s")
            script.add_segment(seg, "BGM_Music")

    # 6. SFX Track (optional cues like 'ting', 'whoosh')
    sfx_list = plan.get("sfx_clips", [])
    if sfx_list:
        script.add_track(cc.TrackType.audio, "SFX_Accents", relative_index=2)
        for sfx in sfx_list:
            s_mat = cc.AudioMaterial(str(Path(sfx["path"]).resolve()))
            t_start = _sec_to_us(float(sfx["timeline_start"]))
            dur = (
                _sec_to_us(float(sfx["duration"]))
                if sfx.get("duration") is not None
                else s_mat.duration
            )
            vol = (
                db_to_linear_volume(float(sfx["volume_db"]))
                if "volume_db" in sfx
                else float(sfx.get("volume", 0.8))
            )
            seg = cc.AudioSegment(
                s_mat,
                cc.Timerange(t_start, dur),
                volume=vol,
            )
            script.add_segment(seg, "SFX_Accents")

    # 7. Subtitles via SRT file
    srt_cfg = plan.get("subtitles_srt")
    if srt_cfg:
        srt_path = Path(srt_cfg["path"]).resolve()
        sub_style = cc.TextStyle(
            size=float(srt_cfg.get("size", 7.5)),
            bold=bool(srt_cfg.get("bold", True)),
            color=_hex_to_rgb_tuple(str(srt_cfg.get("color", "#FFFFFF"))),
            auto_wrapping=True,
        )
        sub_clip = cc.ClipSettings(
            transform_y=float(srt_cfg.get("transform_y", -0.72))
        )
        script.import_srt(
            str(srt_path),
            track_name=str(srt_cfg.get("track_name", "Subtitles_VN")),
            time_offset=float(srt_cfg.get("time_offset_sec", 0.0)),
            text_style=sub_style,
            clip_settings=sub_clip,
        )

    # 8. Direct Text / Callout Segments
    text_items = plan.get("text_segments", [])
    if text_items:
        script.add_track(cc.TrackType.text, "Text_Callouts", relative_index=1)
        for item in text_items:
            t_start = _sec_to_us(float(item["timeline_start"]))
            dur = _sec_to_us(float(item.get("duration", 3.0)))
            style = cc.TextStyle(
                size=float(item.get("size", 9.0)),
                bold=bool(item.get("bold", True)),
                color=_hex_to_rgb_tuple(str(item.get("color", "#FFFFFF"))),
                auto_wrapping=True,
            )
            border = (
                cc.TextBorder(
                    color=_hex_to_rgb_tuple(str(item.get("border_color", "#000000"))),
                    width=float(item.get("border_width", 35.0)),
                )
                if item.get("border", True)
                else None
            )
            bg = (
                cc.TextBackground(
                    color=str(item.get("bg_color", "#0F172A")),
                    alpha=float(item.get("bg_alpha", 0.82)),
                    round_radius=float(item.get("bg_radius", 0.18)),
                )
                if item.get("bg_color")
                else None
            )
            clip_set = cc.ClipSettings(
                scale_x=float(item.get("scale", 1.0)),
                scale_y=float(item.get("scale", 1.0)),
                transform_x=float(item.get("x", 0.0)),
                transform_y=float(item.get("y", -0.65)),
            )
            seg = cc.TextSegment(
                str(item["text"]),
                cc.Timerange(t_start, dur),
                style=style,
                border=border,
                background=bg,
                clip_settings=clip_set,
            )
            script.add_segment(seg, "Text_Callouts")

    script.save()

    meta_sync = _sync_draft_meta_info(draft_dir, draft_name, drafts_root)
    root_updated = _register_in_root_meta_info(
        drafts_root, draft_dir, draft_name, meta_sync["draft_id"], meta_sync["duration_us"]
    )

    return {
        "draft_name": draft_name,
        "draft_dir": str(draft_dir),
        "mode": mode,
        "backup_dir": backup["backup_dir"],
        "generated_cards": generated_cards,
        "meta_sync": meta_sync,
        "root_meta_updated": root_updated,
    }
