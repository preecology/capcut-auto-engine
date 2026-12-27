"""Optional offline Vietnamese TTS & Voice Cloning via VieNeu-TTS (0 VND local).

Implements the practical quality tip from the guide:
- Automatically splits long Vietnamese scripts into natural 15–30 word chunks at
  punctuation boundaries so intonation stays natural instead of flat/robotic.
- Lazy-imports `vieneu` so the core engine works cleanly even without TTS installed.
- Optionally applies 2-pass FFmpeg -15.5 LUFS loudness normalization to the output WAV.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

import numpy as np
import soundfile as sf

from .audio_processor import normalize_loudness


def split_vietnamese_chunks(
    text: str, min_words: int = 15, max_words: int = 30
) -> List[str]:
    """Split Vietnamese narration text into natural 15–30 word clauses for smooth TTS pacing."""
    cleaned = re.sub(r"\s+", " ", text.strip())
    if not cleaned:
        return []

    # First split by strong sentence punctuation, keeping punctuation attached
    raw_sentences = re.split(r"(?<=[.!?…;])\s+", cleaned)
    chunks: List[str] = []
    buffer: List[str] = []

    def _flush() -> None:
        if buffer:
            chunks.append(" ".join(buffer).strip())
            buffer.clear()

    for sent in raw_sentences:
        sent = sent.strip()
        if not sent:
            continue
        words = sent.split()
        if len(words) <= max_words:
            if len(buffer) + len(words) <= max_words:
                buffer.extend(words)
                if len(buffer) >= min_words:
                    _flush()
            else:
                _flush()
                buffer.extend(words)
                if len(buffer) >= min_words:
                    _flush()
        else:
            # Break long sentences cleanly along commas/colons first
            _flush()
            subclauses = re.split(r"(?<=[,:—-])\s+", sent)
            for clause in subclauses:
                cwords = clause.split()
                if not cwords:
                    continue
                if len(cwords) > max_words:
                    # Hard-wrap exceptionally long unpunctuated clauses
                    for i in range(0, len(cwords), max_words):
                        part = cwords[i : i + max_words]
                        if len(buffer) + len(part) <= max_words:
                            buffer.extend(part)
                        else:
                            _flush()
                            buffer.extend(part)
                    _flush()
                elif len(buffer) + len(cwords) <= max_words:
                    buffer.extend(cwords)
                    if len(buffer) >= min_words:
                        _flush()
                else:
                    _flush()
                    buffer.extend(cwords)
            _flush()

    _flush()
    return chunks


def synthesize_vietnamese_voice(
    text: str,
    output_wav: Path,
    ref_audio: Optional[Path] = None,
    ref_text: Optional[str] = None,
    preset_voice_id: Optional[str] = None,
    pause_sec: float = 0.22,
    normalize_lufs: Optional[float] = -15.5,
    precision: Optional[str] = None,
) -> dict:
    """Synthesize or clone Vietnamese narration offline using VieNeu-TTS (`pip install vieneu`)."""
    try:
        from vieneu import Vieneu  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ImportError(
            "Chưa cài gói tùy chọn VieNeu-TTS. Hãy chạy:\n"
            "  pip install -r requirements-tts.txt\n"
            "(Hoặc dùng giọng thật tự thu bằng điện thoại rồi chạy lệnh `audio` để cắt khoảng lặng & chuẩn hóa -15.5 LUFS)."
        ) from exc

    chunks = split_vietnamese_chunks(text, min_words=15, max_words=30)
    if not chunks:
        raise ValueError("Nội dung kịch bản trống, không thể tạo giọng đọc.")

    kwargs = {}
    if precision:
        kwargs["precision"] = precision
    tts = Vieneu(**kwargs)

    voice_obj = None
    if preset_voice_id and not ref_audio:
        voice_obj = tts.get_preset_voice(preset_voice_id)

    rendered_segments: List[np.ndarray] = []
    sample_rate = 24000
    tmp_dir = output_wav.resolve().parent / "_tts_chunks"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    for idx, chunk in enumerate(chunks, start=1):
        infer_kwargs = {"text": chunk}
        if ref_audio is not None:
            infer_kwargs["ref_audio"] = str(ref_audio.resolve())
            if ref_text:
                infer_kwargs["ref_text"] = ref_text
        elif voice_obj is not None:
            infer_kwargs["voice"] = voice_obj

        audio_data = tts.infer(**infer_kwargs)
        chunk_wav = tmp_dir / f"chunk_{idx:03d}.wav"
        if hasattr(tts, "save"):
            tts.save(audio_data, str(chunk_wav))
            wav_arr, sr = sf.read(str(chunk_wav), dtype="float32")
        else:
            wav_arr = np.asarray(audio_data, dtype="float32")
            sr = sample_rate
            sf.write(str(chunk_wav), wav_arr, sr)

        sample_rate = sr
        rendered_segments.append(wav_arr)
        if idx < len(chunks) and pause_sec > 0:
            gap = np.zeros(int(sr * pause_sec), dtype="float32")
            rendered_segments.append(gap)

    combined = np.concatenate(rendered_segments, axis=0)
    raw_out = output_wav.resolve()
    raw_out.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(raw_out), combined, sample_rate)

    norm_report = None
    final_path = raw_out
    if normalize_lufs is not None:
        norm_out = raw_out.with_name(f"{raw_out.stem}_{abs(normalize_lufs):.1f}LUFS.wav")
        norm_report = normalize_loudness(raw_out, norm_out, target_lufs=normalize_lufs)
        final_path = norm_out

    return {
        "chunks_count": len(chunks),
        "chunks": chunks,
        "sample_rate": sample_rate,
        "raw_wav": str(raw_out),
        "final_wav": str(final_path),
        "normalized_report": norm_report,
    }
