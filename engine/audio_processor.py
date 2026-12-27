"""FFmpeg audio processing: silence removal, audio extraction, and -15.5 LUFS normalization.

Strictly non-destructive: always reads from original media and writes processed
derivatives to a separate workspace directory.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple


@dataclass
class SpeechInterval:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, round(self.end - self.start, 4))


def db_to_linear_volume(db: float) -> float:
    """Convert dB offset (e.g., -20.0 dB for BGM) into CapCut linear volume gain."""
    return round(math.pow(10.0, db / 20.0), 4)


def _get_media_duration(media_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(res.stdout.strip())


def extract_audio(
    input_media: Path,
    output_wav: Path,
    sample_rate: int = 48000,
    channels: int = 1,
) -> Path:
    """Extract clean PCM WAV audio from a video or audio file without modifying the source."""
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_media),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        str(output_wav),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return output_wav.resolve()


def detect_speech_intervals(
    media_path: Path,
    noise_threshold_db: float = -35.0,
    min_silence_duration: float = 0.45,
    padding_sec: float = 0.12,
) -> Tuple[List[SpeechInterval], float]:
    """Detect non-silent intervals using FFmpeg silencedetect.

    Returns (keep_intervals, total_duration_sec). Adds padding_sec around each kept
    speech segment to avoid clipping Vietnamese trailing syllables (avoiding cụt chữ).
    """
    total_duration = _get_media_duration(media_path)
    cmd = [
        "ffmpeg",
        "-i",
        str(media_path),
        "-af",
        f"silencedetect=noise={noise_threshold_db}dB:d={min_silence_duration}",
        "-f",
        "null",
        "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    stderr = res.stderr

    silence_starts: List[float] = []
    silence_ends: List[float] = []

    for line in stderr.splitlines():
        m_start = re.search(r"silence_start:\s*([0-9.]+)", line)
        if m_start:
            silence_starts.append(float(m_start.group(1)))
        m_end = re.search(r"silence_end:\s*([0-9.]+)", line)
        if m_end:
            silence_ends.append(float(m_end.group(1)))

    # Pair silences cleanly
    silences: List[Tuple[float, float]] = []
    for idx, s_start in enumerate(silence_starts):
        s_end = silence_ends[idx] if idx < len(silence_ends) else total_duration
        if s_end > s_start:
            silences.append((s_start, s_end))

    if not silences:
        return [SpeechInterval(0.0, round(total_duration, 3))], total_duration

    raw_keep: List[SpeechInterval] = []
    cursor = 0.0
    for s_start, s_end in silences:
        if s_start > cursor + 0.05:
            seg_start = max(0.0, cursor - padding_sec)
            seg_end = min(total_duration, s_start + padding_sec)
            raw_keep.append(SpeechInterval(round(seg_start, 3), round(seg_end, 3)))
        cursor = s_end

    if cursor < total_duration - 0.05:
        seg_start = max(0.0, cursor - padding_sec)
        raw_keep.append(SpeechInterval(round(seg_start, 3), round(total_duration, 3)))

    # Merge overlapping or nearly touching padded intervals
    merged: List[SpeechInterval] = []
    for seg in raw_keep:
        if merged and seg.start <= merged[-1].end + 0.05:
            merged[-1].end = max(merged[-1].end, seg.end)
        else:
            merged.append(seg)

    if not merged:
        merged = [SpeechInterval(0.0, round(total_duration, 3))]

    return merged, total_duration


def remove_silence_audio(
    input_audio: Path,
    output_audio: Path,
    noise_threshold_db: float = -35.0,
    min_silence_duration: float = 0.45,
    padding_sec: float = 0.12,
) -> dict:
    """Create a silence-trimmed derivative audio file while preserving original audio."""
    intervals, total_duration = detect_speech_intervals(
        input_audio,
        noise_threshold_db=noise_threshold_db,
        min_silence_duration=min_silence_duration,
        padding_sec=padding_sec,
    )
    output_audio.parent.mkdir(parents=True, exist_ok=True)

    filter_parts = []
    concat_inputs = []
    for idx, seg in enumerate(intervals):
        filter_parts.append(
            f"[0:a]atrim=start={seg.start:.3f}:end={seg.end:.3f},asetpts=PTS-STARTPTS[a{idx}]"
        )
        concat_inputs.append(f"[a{idx}]")

    filter_complex = (
        ";".join(filter_parts)
        + f";{''.join(concat_inputs)}concat=n={len(intervals)}:v=0:a=1[aout]"
    )

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_audio),
        "-filter_complex",
        filter_complex,
        "-map",
        "[aout]",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "48000",
        str(output_audio),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    new_duration = _get_media_duration(output_audio)

    return {
        "input_path": str(input_audio.resolve()),
        "output_path": str(output_audio.resolve()),
        "original_duration_sec": round(total_duration, 3),
        "trimmed_duration_sec": round(new_duration, 3),
        "saved_sec": round(max(0.0, total_duration - new_duration), 3),
        "kept_intervals": [
            {"start": s.start, "end": s.end, "duration": s.duration} for s in intervals
        ],
    }


def normalize_loudness(
    input_audio: Path,
    output_audio: Path,
    target_lufs: float = -15.5,
    true_peak_db: float = -1.5,
    lra: float = 11.0,
) -> dict:
    """2-pass FFmpeg EBU R128 loudness normalization to -15.5 LUFS (phone-ready voice standard)."""
    output_audio.parent.mkdir(parents=True, exist_ok=True)

    # Pass 1: measure loudness stats
    measure_cmd = [
        "ffmpeg",
        "-i",
        str(input_audio),
        "-af",
        f"loudnorm=I={target_lufs}:TP={true_peak_db}:LRA={lra}:print_format=json",
        "-f",
        "null",
        "-",
    ]
    p1 = subprocess.run(measure_cmd, capture_output=True, text=True, check=False)
    json_match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p1.stderr, re.DOTALL)

    if json_match:
        stats = json.loads(json_match.group(0))
        input_i = stats.get("input_i", "-24.0")
        input_tp = stats.get("input_tp", "-2.0")
        input_lra = stats.get("input_lra", "7.0")
        input_thresh = stats.get("input_thresh", "-34.0")
        offset = stats.get("target_offset", "0.0")

        # Fallback to single-pass if input is near-silent (-inf)
        if any(str(v).lower() in {"-inf", "inf", "nan"} for v in [input_i, input_tp]):
            af = f"loudnorm=I={target_lufs}:TP={true_peak_db}:LRA={lra}"
            mode = "1-pass-fallback"
        else:
            af = (
                f"loudnorm=I={target_lufs}:TP={true_peak_db}:LRA={lra}:"
                f"measured_I={input_i}:measured_TP={input_tp}:"
                f"measured_LRA={input_lra}:measured_thresh={input_thresh}:"
                f"offset={offset}:linear=true:print_format=summary"
            )
            mode = "2-pass-linear"
    else:
        stats = {}
        af = f"loudnorm=I={target_lufs}:TP={true_peak_db}:LRA={lra}"
        mode = "1-pass-fallback"

    ext = output_audio.suffix.lower()
    codec_args = ["-acodec", "pcm_s16le", "-ar", "48000"] if ext == ".wav" else ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]

    pass2_cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_audio),
        "-af",
        af,
        *codec_args,
        str(output_audio),
    ]
    subprocess.run(pass2_cmd, capture_output=True, text=True, check=True)

    return {
        "input_path": str(input_audio.resolve()),
        "output_path": str(output_audio.resolve()),
        "target_lufs": target_lufs,
        "true_peak_db": true_peak_db,
        "mode": mode,
        "measured_input": stats,
    }


def process_voice_pipeline(
    input_media: Path,
    workspace_dir: Path,
    trim_silence: bool = True,
    target_lufs: float = -15.5,
    noise_threshold_db: float = -35.0,
    min_silence_duration: float = 0.45,
) -> dict:
    """Full non-destructive voice prep pipeline: extract -> trim silence -> -15.5 LUFS."""
    work = workspace_dir.resolve()
    work.mkdir(parents=True, exist_ok=True)
    stem = input_media.stem.replace(" ", "_")

    extracted = work / f"{stem}_extracted.wav"
    extract_audio(input_media, extracted)

    current = extracted
    silence_report: Optional[dict] = None
    if trim_silence:
        trimmed = work / f"{stem}_nosilence.wav"
        silence_report = remove_silence_audio(
            current,
            trimmed,
            noise_threshold_db=noise_threshold_db,
            min_silence_duration=min_silence_duration,
        )
        current = trimmed

    final_voice = work / f"{stem}_voice_{abs(target_lufs):.1f}LUFS.wav"
    norm_report = normalize_loudness(current, final_voice, target_lufs=target_lufs)

    return {
        "source_media": str(input_media.resolve()),
        "extracted_wav": str(extracted.resolve()),
        "silence_report": silence_report,
        "normalized_report": norm_report,
        "final_voice_wav": str(final_voice.resolve()),
    }
