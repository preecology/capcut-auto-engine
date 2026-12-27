"""'Show, Don't Tell' Style Cloner (Mẹo 'Làm mẫu ở giây 00:30 rồi nhân bản').

Reads a hand-crafted reference text segment (plus optional paired SFX such as a
'ting' sound at the exact same timestamp) from `draft_content.json` and clones
its complete styling (font, size, color, stroke, shadow, background, position,
scale, animations, text effects, and paired SFX) across other text segments or
new target timestamps — 100% offline local JSON with automatic backup.
"""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .draft_builder import _sync_draft_meta_info
from .safety import (
    assert_capcut_closed,
    backup_draft_and_root_meta,
    enforce_offline_json_only_guard,
)

SEC = 1_000_000

# Extra material collections in CapCut draft_content.json referenced by segment.extra_material_refs
EXTRA_MATERIAL_BUCKETS = (
    "material_animations",
    "effects",
    "text_templates",
    "speeds",
    "sound_channel_mappings",
    "vocal_separations",
)


def parse_timestamp(ts: str | float | int) -> float:
    """Parse '00:30', '01:15.5', or numeric seconds into float seconds."""
    if isinstance(ts, (int, float)):
        return float(ts)
    s = str(ts).strip()
    if ":" in s:
        parts = [float(p) for p in s.split(":")]
        if len(parts) == 2:
            return parts[0] * 60.0 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600.0 + parts[1] * 60.0 + parts[2]
    return float(s.rstrip("s"))


def _index_materials(materials: Dict[str, Any]) -> Dict[str, Tuple[str, dict]]:
    """Map material_id -> (bucket_name, material_dict) across all list buckets."""
    idx: Dict[str, Tuple[str, dict]] = {}
    for bucket, items in materials.items():
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("id"):
                    idx[item["id"]] = (bucket, item)
    return idx


def _find_sample_text_segment(
    content: Dict[str, Any],
    sample_sec: float,
    track_name: Optional[str] = None,
    tolerance_sec: float = 1.0,
) -> Tuple[dict, dict, int]:
    """Locate the text segment covering `sample_sec` (or closest within tolerance)."""
    sample_us = int(round(sample_sec * SEC))
    tol_us = int(round(tolerance_sec * SEC))

    best: Optional[Tuple[int, dict, dict, int]] = None
    for track in content.get("tracks", []):
        if track.get("type") != "text":
            continue
        if track_name and track.get("name") != track_name:
            continue
        for seg_idx, seg in enumerate(track.get("segments", [])):
            tr = seg.get("target_timerange", {})
            start = int(tr.get("start", 0))
            dur = int(tr.get("duration", 0))
            end = start + dur
            if start <= sample_us <= end:
                distance = 0
            else:
                distance = min(abs(sample_us - start), abs(sample_us - end))
            if distance <= tol_us:
                if best is None or distance < best[0]:
                    best = (distance, track, seg, seg_idx)

    if best is None:
        raise LookupError(
            f"Không tìm thấy đoạn chữ mẫu nào quanh mốc {sample_sec:.2f}s "
            f"(sai số ±{tolerance_sec:.2f}s)."
        )
    return best[1], best[2], best[3]


def _find_paired_sfx(
    content: Dict[str, Any],
    sample_start_us: int,
    tolerance_sec: float = 0.40,
    max_sfx_duration_sec: float = 5.0,
) -> Optional[dict]:
    """Detect a short SFX audio clip aligned with the sample text segment (e.g. a 'ting' sound)."""
    tol_us = int(round(tolerance_sec * SEC))
    max_dur_us = int(round(max_sfx_duration_sec * SEC))
    audio_mats = {
        a["id"]: a
        for a in content.get("materials", {}).get("audios", [])
        if isinstance(a, dict) and a.get("id")
    }

    best: Optional[Tuple[int, dict, dict, dict]] = None
    for track in content.get("tracks", []):
        if track.get("type") != "audio":
            continue
        for seg in track.get("segments", []):
            tr = seg.get("target_timerange", {})
            start = int(tr.get("start", 0))
            dur = int(tr.get("duration", 0))
            dist = abs(start - sample_start_us)
            if dist <= tol_us and 0 < dur <= max_dur_us:
                mat = audio_mats.get(seg.get("material_id", ""))
                if mat:
                    if best is None or dist < best[0]:
                        best = (dist, track, seg, mat)

    if best is None:
        return None

    _, track, seg, mat = best
    return {
        "source_track_name": track.get("name", ""),
        "offset_from_text_us": int(seg["target_timerange"]["start"]) - sample_start_us,
        "segment": copy.deepcopy(seg),
        "material": copy.deepcopy(mat),
    }


def extract_style_blueprint(
    draft_dir: Path,
    sample_at: str | float,
    track_name: Optional[str] = None,
    include_paired_sfx: bool = True,
    preset_out: Optional[Path] = None,
) -> dict:
    """Extract a complete reusable style preset from the user's hand-edited sample segment."""
    enforce_offline_json_only_guard()

    content_path = draft_dir.resolve() / "draft_content.json"
    if not content_path.exists():
        raise FileNotFoundError(f"Không tìm thấy draft_content.json trong {draft_dir}")

    content = json.loads(content_path.read_text(encoding="utf-8"))
    sample_sec = parse_timestamp(sample_at)
    track, seg, _ = _find_sample_text_segment(
        content, sample_sec=sample_sec, track_name=track_name
    )

    materials = content.get("materials", {})
    mat_index = _index_materials(materials)
    mat_id = seg.get("material_id", "")
    if mat_id not in mat_index:
        raise KeyError(f"Không tìm thấy text material '{mat_id}' của đoạn mẫu.")

    _, text_mat = mat_index[mat_id]

    extra_refs: List[dict] = []
    for ref_id in seg.get("extra_material_refs", []):
        if ref_id in mat_index:
            bucket, item = mat_index[ref_id]
            extra_refs.append({"bucket": bucket, "data": copy.deepcopy(item)})

    sample_start_us = int(seg["target_timerange"]["start"])
    paired_sfx = (
        _find_paired_sfx(content, sample_start_us) if include_paired_sfx else None
    )

    blueprint = {
        "source_draft": str(draft_dir.resolve()),
        "sample_timestamp_sec": sample_sec,
        "source_track_name": track.get("name", ""),
        "sample_segment_id": seg.get("id", ""),
        "sample_duration_us": int(seg["target_timerange"]["duration"]),
        "segment_template": copy.deepcopy(seg),
        "text_material_template": copy.deepcopy(text_mat),
        "extra_materials": extra_refs,
        "paired_sfx": paired_sfx,
    }

    if preset_out is not None:
        preset_out.parent.mkdir(parents=True, exist_ok=True)
        preset_out.write_text(
            json.dumps(blueprint, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        blueprint["preset_path"] = str(preset_out.resolve())

    return blueprint


def _apply_style_to_text_material(
    template_mat: dict,
    new_text: str,
    new_mat_id: str,
) -> dict:
    """Clone the sample text material, preserving all CapCut styling while swapping text."""
    cloned = copy.deepcopy(template_mat)
    cloned["id"] = new_mat_id

    raw_content = cloned.get("content", "")
    try:
        parsed = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
        if isinstance(parsed, dict):
            parsed["text"] = new_text
            styles = parsed.get("styles")
            if isinstance(styles, list) and styles:
                # Preserve the first rich style run across the entire new string
                primary = copy.deepcopy(styles[0])
                primary["range"] = [0, len(new_text)]
                parsed["styles"] = [primary]
            cloned["content"] = json.dumps(parsed, ensure_ascii=False)
        else:
            cloned["content"] = new_text
    except (json.JSONDecodeError, TypeError):
        cloned["content"] = new_text

    return cloned


def _extract_plain_text(text_mat: dict) -> str:
    raw = text_mat.get("content", "")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and "text" in parsed:
                return str(parsed["text"])
        except json.JSONDecodeError:
            pass
    return str(raw)


def _clone_extra_materials(
    materials: Dict[str, Any], extra_templates: List[dict]
) -> List[str]:
    """Deep-copy linked animations/effects/bubbles with fresh UUIDs into materials."""
    new_refs: List[str] = []
    for entry in extra_templates:
        bucket = entry["bucket"]
        item = copy.deepcopy(entry["data"])
        new_id = uuid.uuid4().hex
        item["id"] = new_id
        materials.setdefault(bucket, []).append(item)
        new_refs.append(new_id)
    return new_refs


def _ensure_sfx_track(content: Dict[str, Any], track_name: str = "Cloned_Style_SFX") -> dict:
    for track in content.get("tracks", []):
        if track.get("type") == "audio" and track.get("name") == track_name:
            return track
    new_track = {
        "attribute": 0,
        "flag": 0,
        "id": uuid.uuid4().hex,
        "is_default_name": False,
        "name": track_name,
        "segments": [],
        "type": "audio",
    }
    content.setdefault("tracks", []).append(new_track)
    return new_track


def _append_cloned_sfx(
    content: Dict[str, Any],
    paired_sfx: dict,
    target_text_start_us: int,
    sfx_track_name: str = "Cloned_Style_SFX",
) -> None:
    """Place a copy of the paired SFX (e.g. 'ting') aligned to target_text_start_us."""
    materials = content.setdefault("materials", {})
    audios = materials.setdefault("audios", [])

    # Ensure the SFX audio material exists in materials.audios
    sfx_mat = paired_sfx["material"]
    sfx_mat_id = sfx_mat["id"]
    if not any(a.get("id") == sfx_mat_id for a in audios):
        audios.append(copy.deepcopy(sfx_mat))

    sfx_seg = copy.deepcopy(paired_sfx["segment"])
    sfx_seg["id"] = uuid.uuid4().hex
    sfx_seg["material_id"] = sfx_mat_id
    sfx_seg["extra_material_refs"] = []
    new_start = max(0, target_text_start_us + int(paired_sfx.get("offset_from_text_us", 0)))
    sfx_seg["target_timerange"]["start"] = new_start

    sfx_track = _ensure_sfx_track(content, track_name=sfx_track_name)
    # Avoid duplicating an SFX already sitting at the exact same timestamp
    for existing in sfx_track.get("segments", []):
        if abs(int(existing["target_timerange"]["start"]) - new_start) < 50_000:
            return
    sfx_track["segments"].append(sfx_seg)


def clone_style_across_draft(
    drafts_root: Path,
    draft_name: str,
    sample_at: str | float,
    source_track_name: Optional[str] = None,
    target_track_name: Optional[str] = None,
    cues: Optional[List[dict]] = None,
    clone_paired_sfx: bool = True,
    preset_out: Optional[Path] = None,
    allow_if_running: bool = False,
) -> dict:
    """Clone style from `sample_at` (e.g. '00:30') across existing segments or new cues.

    Two modes:
    - If `cues` is provided (`[{"start": "00:45", "duration": 3.0, "text": "..."}]`):
      inserts new styled text segments at each cue timestamp (+ paired SFX if enabled).
    - If `cues` is None:
      restylizes all other text segments on `target_track_name` (or all text tracks)
      to match the sample segment (+ adds paired SFX at each restyled segment start).
    """
    enforce_offline_json_only_guard()
    assert_capcut_closed(allow_if_running=allow_if_running)

    drafts = drafts_root.resolve()
    draft_dir = drafts / draft_name
    content_path = draft_dir / "draft_content.json"
    if not content_path.exists():
        raise FileNotFoundError(f"Không tìm thấy dự án '{draft_name}' tại {drafts}")

    # Mandatory backup before mutating draft_content.json
    backup = backup_draft_and_root_meta(
        drafts, draft_name=draft_name, reason="clone_style"
    )

    blueprint = extract_style_blueprint(
        draft_dir=draft_dir,
        sample_at=sample_at,
        track_name=source_track_name,
        include_paired_sfx=clone_paired_sfx,
        preset_out=preset_out,
    )

    content = json.loads(content_path.read_text(encoding="utf-8"))
    materials = content.setdefault("materials", {})
    texts_list: List[dict] = materials.setdefault("texts", [])
    texts_by_id = {t["id"]: t for t in texts_list if isinstance(t, dict) and t.get("id")}

    sample_seg_id = blueprint["sample_segment_id"]
    paired_sfx = blueprint.get("paired_sfx") if clone_paired_sfx else None
    updated_count = 0
    sfx_cloned_count = 0

    if cues:
        # Insert new styled segments onto target_track_name (or the sample's track)
        dest_name = target_track_name or blueprint["source_track_name"] or "Cloned_Text"
        dest_track = next(
            (
                t
                for t in content.get("tracks", [])
                if t.get("type") == "text" and t.get("name") == dest_name
            ),
            None,
        )
        if dest_track is None:
            dest_track = {
                "attribute": 0,
                "flag": 0,
                "id": uuid.uuid4().hex,
                "is_default_name": False,
                "name": dest_name,
                "segments": [],
                "type": "text",
            }
            content.setdefault("tracks", []).append(dest_track)

        for cue in cues:
            start_us = int(round(parse_timestamp(cue["start"]) * SEC))
            dur_us = (
                int(round(float(cue["duration"]) * SEC))
                if cue.get("duration") is not None
                else int(blueprint["sample_duration_us"])
            )
            new_mat_id = uuid.uuid4().hex
            new_mat = _apply_style_to_text_material(
                blueprint["text_material_template"], str(cue["text"]), new_mat_id
            )
            texts_list.append(new_mat)

            new_seg = copy.deepcopy(blueprint["segment_template"])
            new_seg["id"] = uuid.uuid4().hex
            new_seg["material_id"] = new_mat_id
            new_seg["target_timerange"] = {"start": start_us, "duration": dur_us}
            new_seg["extra_material_refs"] = _clone_extra_materials(
                materials, blueprint["extra_materials"]
            )
            dest_track["segments"].append(new_seg)
            updated_count += 1

            # Update total project duration if new segment extends beyond it
            end_us = start_us + dur_us
            if end_us > int(content.get("duration", 0)):
                content["duration"] = end_us

            if paired_sfx:
                _append_cloned_sfx(content, paired_sfx, start_us)
                sfx_cloned_count += 1
    else:
        # Restyle existing text segments in-place (skipping the sample segment itself)
        for track in content.get("tracks", []):
            if track.get("type") != "text":
                continue
            if target_track_name and track.get("name") != target_track_name:
                continue
            for seg in track.get("segments", []):
                if seg.get("id") == sample_seg_id:
                    continue
                old_mat_id = seg.get("material_id", "")
                old_mat = texts_by_id.get(old_mat_id)
                if not old_mat:
                    continue

                plain_text = _extract_plain_text(old_mat)
                styled_mat = _apply_style_to_text_material(
                    blueprint["text_material_template"], plain_text, old_mat_id
                )
                # Replace in-place inside materials.texts
                for i, item in enumerate(texts_list):
                    if item.get("id") == old_mat_id:
                        texts_list[i] = styled_mat
                        break

                # Copy visual transform/position/scale & clone animations/effects
                if "clip" in blueprint["segment_template"]:
                    seg["clip"] = copy.deepcopy(blueprint["segment_template"]["clip"])
                if "uniform_scale" in blueprint["segment_template"]:
                    seg["uniform_scale"] = copy.deepcopy(
                        blueprint["segment_template"]["uniform_scale"]
                    )
                seg["extra_material_refs"] = _clone_extra_materials(
                    materials, blueprint["extra_materials"]
                )
                updated_count += 1

                if paired_sfx:
                    seg_start = int(seg["target_timerange"]["start"])
                    _append_cloned_sfx(content, paired_sfx, seg_start)
                    sfx_cloned_count += 1

    content_path.write_text(
        json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    meta_sync = _sync_draft_meta_info(draft_dir, draft_name, drafts)

    return {
        "draft_name": draft_name,
        "sample_at_sec": blueprint["sample_timestamp_sec"],
        "mode": "insert_cues" if cues else "restyle_existing",
        "updated_text_segments": updated_count,
        "paired_sfx_detected": paired_sfx is not None,
        "sfx_cloned_count": sfx_cloned_count,
        "backup_dir": backup["backup_dir"],
        "preset_path": blueprint.get("preset_path"),
        "meta_sync": meta_sync,
    }
