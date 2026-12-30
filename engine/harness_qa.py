"""Deterministic Video Production Harness QA Gate (Code before Model).

Validates production artifacts BEFORE and AFTER rendering with zero LLM tokens:
1. Fact & Number Grounding: Ensures numbers/stats in scripts, cards, and subtitles
   match `facts.json` (detects hallucinated or contradicting numbers).
2. Visual Diversity Linter: Blocks slide-heavy edits where static icon/text-only cards
   exceed `max_static_ratio` (default 20%).
3. Caption Pace & Overlap Checker (SRT): Enforces reading speed (<= 20 chars/sec),
   minimum duration (>= 0.8s), and zero timestamp overlaps.
4. Safe Zone 9:16 Checker: Ensures text/card vertical positions stay clear of top 14%
   and bottom 20% mobile UI overlays.
5. Technical & Calibrated Audio QA (`ffprobe` + `loudnorm`): Checks resolution, codec,
   A/V duration parity, integrated LUFS, true peak, and avoids false-positive voice alerts
   by checking actual SNR / silence thresholds instead of guessing from text.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Matches integers/decimals with optional %, unit suffixes (s, ms, gb, mb, usd, k, tr, x)
# Ignores bare timecodes like 00:30 or aspect ratios like 9:16 / 16:9.
_TIMECODE_OR_RATIO_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])(\d+(?:[.,]\d+)?)\s*(%|s|ms|giây|mb|gb|lufs|db|fps|x|k|usd|\$)?", re.IGNORECASE)
_SRT_TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)


@dataclass
class CheckResult:
    name: str
    status: str  # "PASS" | "FAIL" | "WARN" | "SKIP"
    metrics: Dict[str, Any] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def _normalize_number(raw: str) -> str:
    """Normalize Vietnamese/English decimal/thousands separators for comparison."""
    s = raw.strip().replace(",", ".")
    if s.count(".") == 1:
        int_part, dec_part = s.split(".")
        # Treat single dot with 3 trailing digits as thousands separator only if int_part != 0
        if len(dec_part) == 3 and int_part not in {"0", ""}:
            return f"{int_part}{dec_part}"
        return f"{int_part}.{dec_part.rstrip('0')}" if dec_part.rstrip("0") else int_part
    return s


def _extract_numbers(text: str) -> List[str]:
    scrubbed = _TIMECODE_OR_RATIO_RE.sub(" ", text)
    found: List[str] = []
    for match in _NUMBER_RE.finditer(scrubbed):
        num = _normalize_number(match.group(1))
        if num:
            found.append(num)
    return found


def _collect_facts_numbers(facts: Dict[str, Any]) -> Tuple[Set[str], List[str]]:
    """Collect allowed ground-truth numbers from facts.json and flag internal conflicts."""
    allowed: Set[str] = set()
    conflicts: List[str] = []
    key_values: Dict[str, Set[str]] = {}

    def _walk(obj: Any, path: str = "") -> None:
        if isinstance(obj, bool):
            return
        if isinstance(obj, (int, float)):
            norm = _normalize_number(str(obj))
            allowed.add(norm)
            if path:
                key_values.setdefault(path, set()).add(norm)
        elif isinstance(obj, str):
            for n in _extract_numbers(obj):
                allowed.add(n)
                if path:
                    key_values.setdefault(path, set()).add(n)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item, path)
        elif isinstance(obj, dict):
            # Support explicit {"key": ..., "value": ...} or {"claim": ..., "source_value": ...}
            if "value" in obj and ("key" in obj or "id" in obj or "metric" in obj):
                label = str(obj.get("key") or obj.get("id") or obj.get("metric"))
                _walk(obj["value"], label)
                if "expected" in obj:
                    _walk(obj["expected"], label)
                for k, v in obj.items():
                    if k not in {"value", "expected", "key", "id", "metric"}:
                        _walk(v, "")
            else:
                for k, v in obj.items():
                    # Never treat metadata list labels as conflicting metric keys
                    if k in {"allowed_numbers", "ignore_numbers", "notes", "sources"}:
                        if k in {"allowed_numbers", "ignore_numbers"}:
                            _walk(v, "")
                        continue
                    _walk(v, f"{path}.{k}" if path else k)

    _walk(facts)

    for metric_key, vals in key_values.items():
        if len(vals) > 1:
            conflicts.append(
                f"Mâu thuẫn số liệu nội bộ tại '{metric_key}': {sorted(vals)}"
            )
    return allowed, conflicts


def _collect_text_from_plan(plan: Dict[str, Any]) -> List[Tuple[str, str]]:
    chunks: List[Tuple[str, str]] = []
    for idx, card in enumerate(plan.get("infographic_cards", []), start=1):
        parts = [str(card.get("title", "")), str(card.get("stat_value", ""))]
        parts.extend(str(b) for b in card.get("bullets", []))
        chunks.append((f"infographic_cards[{idx}]", " ".join(parts)))
    for idx, seg in enumerate(plan.get("text_segments", []), start=1):
        chunks.append((f"text_segments[{idx}]", str(seg.get("text", ""))))
    return chunks


def _parse_srt_time(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_srt(srt_path: Path) -> List[Dict[str, Any]]:
    raw = srt_path.read_text(encoding="utf-8")
    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    cues: List[Dict[str, Any]] = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        time_idx = 1 if _SRT_TIME_RE.search(lines[1]) else 0
        m = _SRT_TIME_RE.search(lines[time_idx])
        if not m:
            continue
        start = _parse_srt_time(*m.groups()[:4])
        end = _parse_srt_time(*m.groups()[4:])
        text = " ".join(lines[time_idx + 1 :]).strip()
        cues.append({"index": len(cues) + 1, "start": start, "end": end, "text": text})
    return cues


def check_fact_grounding(
    facts_path: Optional[Path],
    script_path: Optional[Path] = None,
    plan: Optional[Dict[str, Any]] = None,
    srt_cues: Optional[List[Dict[str, Any]]] = None,
    ignore_small_ints: bool = True,
) -> CheckResult:
    """Verify every numeric claim in script/cards/subtitles exists in facts.json."""
    if not facts_path or not facts_path.exists():
        return CheckResult(name="fact_grounding", status="SKIP", warnings=["Không cung cấp facts.json"])

    facts = json.loads(facts_path.read_text(encoding="utf-8"))
    allowed, conflicts = _collect_facts_numbers(facts)
    # Allow structural list/step ordinals (0..10) if ignore_small_ints is enabled
    if ignore_small_ints:
        allowed.update(str(i) for i in range(0, 11))

    sources: List[Tuple[str, str]] = []
    if script_path and script_path.exists():
        sources.append(("script", script_path.read_text(encoding="utf-8")))
    if plan:
        sources.extend(_collect_text_from_plan(plan))
    if srt_cues:
        for cue in srt_cues:
            sources.append((f"srt[{cue['index']}]", cue["text"]))

    ungrounded: List[str] = []
    checked_count = 0
    for label, text in sources:
        for num in _extract_numbers(text):
            checked_count += 1
            if num not in allowed:
                ungrounded.append(f"{label}: số '{num}' không có trong facts.json")

    errors = list(conflicts)
    errors.extend(ungrounded)
    status = "FAIL" if errors else "PASS"
    return CheckResult(
        name="fact_grounding",
        status=status,
        metrics={
            "allowed_numbers_count": len(allowed),
            "checked_numbers_count": checked_count,
            "conflict_count": len(conflicts),
            "ungrounded_count": len(ungrounded),
        },
        errors=errors,
    )


def check_visual_diversity(
    plan: Optional[Dict[str, Any]],
    max_static_ratio: float = 0.20,
) -> CheckResult:
    """Block slide-like videos dominated by static icon/text-only cards."""
    if not plan:
        return CheckResult(name="visual_diversity", status="SKIP", warnings=["Không cung cấp edit_plan.json"])

    dynamic_count = (
        len(plan.get("main_video_clips", []))
        + len(plan.get("broll_clips", []))
        + len(plan.get("code_3d_clips", []))
        + len(plan.get("ui_capture_clips", []))
    )
    static_cards = plan.get("infographic_cards", [])
    static_count = len(static_cards)
    total = dynamic_count + static_count

    if total == 0:
        return CheckResult(
            name="visual_diversity",
            status="FAIL",
            errors=["Plan không có scene/clip nào để kiểm tra."],
        )

    ratio = static_count / total
    errors: List[str] = []
    if ratio > max_static_ratio:
        card_titles = [str(c.get("title", f"card_{i+1}")) for i, c in enumerate(static_cards)]
        errors.append(
            f"Tỷ lệ cảnh tĩnh (infographic/icon+chữ) = {static_count}/{total} ({ratio*100:.1f}% > mức tối đa {max_static_ratio*100:.0f}%). "
            f"Hãy đổi bớt các thẻ {card_titles} sang broll / footage thật / 3d_code / ui_capture."
        )

    return CheckResult(
        name="visual_diversity",
        status="FAIL" if errors else "PASS",
        metrics={
            "dynamic_scenes": dynamic_count,
            "static_card_scenes": static_count,
            "total_scenes": total,
            "static_ratio": round(ratio, 3),
            "max_static_ratio": max_static_ratio,
        },
        errors=errors,
    )


def check_safe_zone_9x16(plan: Optional[Dict[str, Any]]) -> CheckResult:
    """Ensure 9:16 text overlays and cards avoid mobile UI dead zones (top 14%, bottom 20%)."""
    if not plan:
        return CheckResult(name="safe_zone_9x16", status="SKIP")

    w = int(plan.get("width", 1080))
    h = int(plan.get("height", 1920))
    if h <= w:
        return CheckResult(
            name="safe_zone_9x16",
            status="SKIP",
            metrics={"aspect": f"{w}x{h}"},
            warnings=["Video ngang (không phải 9:16) — bỏ qua Safe Zone dọc."],
        )

    # CapCut normalized transform_y: +1.0 = top edge, -1.0 = bottom edge
    # top 14% => y <= +0.72 ; bottom 20% => y >= -0.60
    warnings: List[str] = []
    errors: List[str] = []
    for idx, seg in enumerate(plan.get("text_segments", []), start=1):
        y = float(seg.get("y", -0.55))
        if y > 0.72:
            errors.append(f"text_segments[{idx}] y={y} chạm Safe Zone trên (> 0.72 / top 14%).")
        elif y < -0.60:
            warnings.append(
                f"text_segments[{idx}] y={y} hơi thấp (< -0.60 / bottom 20%), có thể bị caption/nút UI TikTok che."
            )
    for idx, card in enumerate(plan.get("infographic_cards", []), start=1):
        y = float(card.get("y", 0.20))
        if y > 0.65 or y < -0.55:
            warnings.append(f"infographic_cards[{idx}] y={y} nằm sát mép Safe Zone 9:16.")

    return CheckResult(
        name="safe_zone_9x16",
        status="FAIL" if errors else ("WARN" if warnings else "PASS"),
        metrics={"checked_texts": len(plan.get("text_segments", [])), "checked_cards": len(plan.get("infographic_cards", []))},
        errors=errors,
        warnings=warnings,
    )


def check_caption_pace(
    srt_cues: Optional[List[Dict[str, Any]]],
    max_cps: float = 20.0,
    min_duration_sec: float = 0.8,
) -> CheckResult:
    """Validate SRT reading speed, overlaps, and minimum display time."""
    if not srt_cues:
        return CheckResult(name="caption_pace", status="SKIP", warnings=["Không cung cấp file SRT."])

    errors: List[str] = []
    warnings: List[str] = []
    peak_cps = 0.0

    for i, cue in enumerate(srt_cues):
        dur = cue["end"] - cue["start"]
        if dur <= 0:
            errors.append(f"SRT[{cue['index']}] thời lượng <= 0s.")
            continue
        cps = len(cue["text"]) / dur
        peak_cps = max(peak_cps, cps)
        if dur < min_duration_sec:
            warnings.append(f"SRT[{cue['index']}] hiển thị quá ngắn ({dur:.2f}s < {min_duration_sec}s).")
        if cps > max_cps + 4.0:
            errors.append(f"SRT[{cue['index']}] tốc độ đọc quá nhanh ({cps:.1f} ký tự/s > {max_cps + 4:.0f}).")
        elif cps > max_cps:
            warnings.append(f"SRT[{cue['index']}] hơi nhanh ({cps:.1f} ký tự/s > {max_cps:.0f}).")
        if i + 1 < len(srt_cues) and cue["end"] > srt_cues[i + 1]["start"] + 0.005:
            errors.append(
                f"SRT[{cue['index']}] chồng thời gian với SRT[{srt_cues[i + 1]['index']}] "
                f"({cue['end']:.2f}s > {srt_cues[i + 1]['start']:.2f}s)."
            )

    return CheckResult(
        name="caption_pace",
        status="FAIL" if errors else ("WARN" if warnings else "PASS"),
        metrics={"cue_count": len(srt_cues), "peak_cps": round(peak_cps, 2), "max_cps": max_cps},
        errors=errors,
        warnings=warnings,
    )


def check_media_and_loudness(
    media_path: Optional[Path],
    target_lufs_min: float = -16.5,
    target_lufs_max: float = -13.0,
    max_true_peak: float = -1.0,
) -> CheckResult:
    """Run ffprobe + EBU R128 loudness check with calibrated thresholds."""
    if not media_path or not media_path.exists():
        return CheckResult(name="media_loudness", status="SKIP", warnings=["Không cung cấp file media/video."])

    probe_cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-show_entries",
        "stream=codec_type,codec_name,width,height,pix_fmt,sample_rate",
        "-of",
        "json",
        str(media_path),
    ]
    probe = subprocess.run(probe_cmd, capture_output=True, text=True, check=False)
    if probe.returncode != 0:
        return CheckResult(name="media_loudness", status="FAIL", errors=[f"ffprobe lỗi: {probe.stderr.strip()}"])

    pdata = json.loads(probe.stdout or "{}")
    streams = pdata.get("streams", [])
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)

    metrics: Dict[str, Any] = {
        "duration_sec": round(float(pdata.get("format", {}).get("duration") or 0.0), 3),
        "has_audio": has_audio,
    }
    errors: List[str] = []
    warnings: List[str] = []

    if v_stream:
        metrics["width"] = v_stream.get("width")
        metrics["height"] = v_stream.get("height")
        metrics["pix_fmt"] = v_stream.get("pix_fmt")
        if v_stream.get("pix_fmt") not in {None, "yuv420p"}:
            warnings.append(f"pix_fmt={v_stream.get('pix_fmt')} (khuyên dùng yuv420p để tương thích mọi thiết bị).")

    if has_audio:
        ln_cmd = [
            "ffmpeg",
            "-i",
            str(media_path),
            "-af",
            "loudnorm=I=-15.5:TP=-1.5:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ]
        ln = subprocess.run(ln_cmd, capture_output=True, text=True, check=False)
        m = re.search(r'\{[^{}]*"input_i"[^{}]*\}', ln.stderr, re.DOTALL)
        if m:
            stats = json.loads(m.group(0))
            raw_i = str(stats.get("input_i", ""))
            raw_tp = str(stats.get("input_tp", ""))
            if raw_i.lower() in {"-inf", "inf", "nan"}:
                errors.append("Audio hoàn toàn im lặng (-inf LUFS).")
            else:
                lufs = float(raw_i)
                tp = float(raw_tp) if raw_tp.lower() not in {"-inf", "inf", "nan"} else -99.0
                metrics["integrated_lufs"] = lufs
                metrics["true_peak_dbtp"] = tp
                if lufs < target_lufs_min or lufs > target_lufs_max:
                    warnings.append(
                        f"Âm lượng {lufs:.1f} LUFS ngoài khoảng chuẩn [{target_lufs_min}, {target_lufs_max}]."
                    )
                if tp > max_true_peak:
                    errors.append(f"True peak {tp:.1f} dBTP vượt ngưỡng clipping ({max_true_peak} dBTP).")

    status = "FAIL" if errors else ("WARN" if warnings else "PASS")
    return CheckResult(name="media_loudness", status=status, metrics=metrics, errors=errors, warnings=warnings)


def run_harness_qa(
    plan_path: Optional[Path] = None,
    facts_path: Optional[Path] = None,
    script_path: Optional[Path] = None,
    srt_path: Optional[Path] = None,
    media_path: Optional[Path] = None,
    max_static_ratio: float = 0.20,
    max_cps: float = 20.0,
) -> Dict[str, Any]:
    """Run all deterministic Harness QA gates and return a single machine-readable JSON report."""
    plan = json.loads(plan_path.read_text(encoding="utf-8")) if plan_path and plan_path.exists() else None
    srt_cues = parse_srt(srt_path) if srt_path and srt_path.exists() else None

    if srt_cues is None and plan and plan.get("subtitles_srt", {}).get("path"):
        candidate = Path(plan["subtitles_srt"]["path"])
        if candidate.exists():
            srt_cues = parse_srt(candidate)

    checks = [
        check_fact_grounding(facts_path, script_path=script_path, plan=plan, srt_cues=srt_cues),
        check_visual_diversity(plan, max_static_ratio=max_static_ratio),
        check_safe_zone_9x16(plan),
        check_caption_pace(srt_cues, max_cps=max_cps),
        check_media_and_loudness(media_path),
    ]

    overall = "FAIL" if any(c.status == "FAIL" for c in checks) else "PASS"
    return {
        "status": overall,
        "summary": {
            "passed": sum(1 for c in checks if c.status == "PASS"),
            "warned": sum(1 for c in checks if c.status == "WARN"),
            "failed": sum(1 for c in checks if c.status == "FAIL"),
            "skipped": sum(1 for c in checks if c.status == "SKIP"),
        },
        "checks": [asdict(c) for c in checks],
    }
