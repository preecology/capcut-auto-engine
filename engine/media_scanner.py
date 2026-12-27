"""Media scanner, preview frame extractor, and Thumbnail candidate scorer.

Reads raw footage strictly read-only using pymediainfo (with ffprobe fallback)
and extracts preview frames + sharpness/exposure scores via FFmpeg + Pillow + NumPy.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

import imageio.v3 as iio
import numpy as np
from PIL import Image

try:
    from pymediainfo import MediaInfo
except ImportError:
    MediaInfo = None  # type: ignore[assignment]

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


@dataclass
class PreviewFrame:
    timestamp_sec: float
    image_path: str
    sharpness_score: float
    brightness_score: float
    contrast_score: float
    thumbnail_score: float


@dataclass
class MediaAssetInfo:
    path: str
    filename: str
    kind: str  # "video" | "audio" | "image"
    size_bytes: int
    duration_sec: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    aspect_ratio: str = ""
    has_audio: bool = False
    audio_sample_rate: int = 0
    codec: str = ""
    preview_frames: List[PreviewFrame] = field(default_factory=list)


def _probe_with_ffprobe(file_path: Path) -> dict:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(file_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not res.stdout.strip():
        return {}
    return json.loads(res.stdout)


def _parse_fps(raw_fps: str) -> float:
    if not raw_fps:
        return 0.0
    if "/" in raw_fps:
        num, den = raw_fps.split("/", 1)
        try:
            d = float(den)
            return round(float(num) / d, 3) if d else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(raw_fps), 3)
    except ValueError:
        return 0.0


def _aspect_label(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return ""
    ratio = width / height
    if abs(ratio - 16 / 9) < 0.08:
        return "16:9"
    if abs(ratio - 9 / 16) < 0.08:
        return "9:16"
    if abs(ratio - 1.0) < 0.06:
        return "1:1"
    if abs(ratio - 4 / 5) < 0.06:
        return "4:5"
    return f"{width}x{height}"


def probe_media_file(file_path: Path) -> MediaAssetInfo:
    """Read technical metadata from a single media file without modifying it."""
    path = file_path.resolve()
    ext = path.suffix.lower()
    if ext in VIDEO_EXTS:
        kind = "video"
    elif ext in AUDIO_EXTS:
        kind = "audio"
    elif ext in IMAGE_EXTS:
        kind = "image"
    else:
        raise ValueError(f"Unsupported media file extension: {path.name}")

    info = MediaAssetInfo(
        path=str(path),
        filename=path.name,
        kind=kind,
        size_bytes=path.stat().st_size,
    )

    if kind == "image":
        with Image.open(path) as img:
            info.width, info.height = img.size
            info.aspect_ratio = _aspect_label(info.width, info.height)
            info.codec = img.format or ext.lstrip(".").upper()
        return info

    # Prefer pymediainfo as documented in the guide; fallback to ffprobe if unavailable.
    parsed = False
    if MediaInfo is not None:
        try:
            mi = MediaInfo.parse(str(path))
            for track in mi.tracks:
                if track.track_type == "General" and track.duration:
                    info.duration_sec = round(float(track.duration) / 1000.0, 3)
                elif track.track_type == "Video":
                    info.width = int(track.width or 0)
                    info.height = int(track.height or 0)
                    info.fps = round(float(track.frame_rate or 0.0), 3)
                    info.codec = str(track.format or "")
                    if not info.duration_sec and track.duration:
                        info.duration_sec = round(float(track.duration) / 1000.0, 3)
                elif track.track_type == "Audio":
                    info.has_audio = True
                    info.audio_sample_rate = int(track.sampling_rate or 0)
                    if not info.codec:
                        info.codec = str(track.format or "")
                    if not info.duration_sec and track.duration:
                        info.duration_sec = round(float(track.duration) / 1000.0, 3)
            parsed = True
        except Exception:
            parsed = False

    if not parsed or (kind == "video" and (info.width == 0 or info.duration_sec == 0.0)):
        data = _probe_with_ffprobe(path)
        fmt = data.get("format", {})
        if fmt.get("duration") and not info.duration_sec:
            info.duration_sec = round(float(fmt["duration"]), 3)
        for stream in data.get("streams", []):
            stype = stream.get("codec_type")
            if stype == "video":
                info.width = info.width or int(stream.get("width") or 0)
                info.height = info.height or int(stream.get("height") or 0)
                info.fps = info.fps or _parse_fps(
                    stream.get("avg_frame_rate") or stream.get("r_frame_rate") or ""
                )
                info.codec = info.codec or str(stream.get("codec_name") or "")
            elif stype == "audio":
                info.has_audio = True
                info.audio_sample_rate = info.audio_sample_rate or int(
                    stream.get("sample_rate") or 0
                )
                if not info.codec:
                    info.codec = str(stream.get("codec_name") or "")

    info.aspect_ratio = _aspect_label(info.width, info.height)
    return info


def _score_frame(img_path: Path) -> Tuple[float, float, float, float]:
    """Compute sharpness (gradient variance), exposure balance, contrast, and composite score."""
    arr = iio.imread(img_path)
    if arr.ndim == 3:
        gray = (
            0.299 * arr[..., 0].astype(np.float32)
            + 0.587 * arr[..., 1].astype(np.float32)
            + 0.114 * arr[..., 2].astype(np.float32)
        )
    else:
        gray = arr.astype(np.float32)

    # Approximate Laplacian variance via second-order finite differences (no OpenCV needed)
    if gray.shape[0] >= 3 and gray.shape[1] >= 3:
        lap = (
            -4.0 * gray[1:-1, 1:-1]
            + gray[:-2, 1:-1]
            + gray[2:, 1:-1]
            + gray[1:-1, :-2]
            + gray[1:-1, 2:]
        )
        sharpness = float(np.var(lap))
    else:
        sharpness = 0.0

    mean_luma = float(np.mean(gray))
    std_luma = float(np.std(gray))

    # Penalize overly dark (<45) or blown-out (>215) frames; ideal midtone ~128
    brightness_score = max(0.0, 1.0 - abs(mean_luma - 128.0) / 128.0)
    contrast_score = min(1.0, std_luma / 64.0)
    norm_sharpness = min(1.0, np.log1p(sharpness) / 8.0)

    composite = round(
        (0.50 * norm_sharpness + 0.25 * brightness_score + 0.25 * contrast_score) * 100.0,
        2,
    )
    return (
        round(sharpness, 2),
        round(brightness_score * 100.0, 2),
        round(contrast_score * 100.0, 2),
        composite,
    )


def extract_preview_frames(
    video_path: Path,
    preview_dir: Path,
    duration_sec: float,
    samples: int = 4,
    max_width: int = 640,
) -> List[PreviewFrame]:
    """Extract evenly spaced preview frames from a video and score each for Thumbnail selection."""
    preview_dir.mkdir(parents=True, exist_ok=True)
    if duration_sec <= 0.1:
        timestamps = [0.0]
    else:
        count = max(1, samples)
        # Avoid black fade-in/fade-out right at 0% and 100%
        timestamps = [
            round(duration_sec * (i + 1) / (count + 1), 2) for i in range(count)
        ]

    frames: List[PreviewFrame] = []
    stem = video_path.stem.replace(" ", "_")
    for idx, ts in enumerate(timestamps, start=1):
        out_img = preview_dir / f"{stem}_frame_{idx:02d}_{ts:.2f}s.jpg"
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{ts:.3f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-vf",
            f"scale='min({max_width},iw)':-2",
            "-q:v",
            "3",
            str(out_img),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0 and out_img.exists() and out_img.stat().st_size > 0:
            sharp, bright, contrast, thumb_score = _score_frame(out_img)
            frames.append(
                PreviewFrame(
                    timestamp_sec=ts,
                    image_path=str(out_img.resolve()),
                    sharpness_score=sharp,
                    brightness_score=bright,
                    contrast_score=contrast,
                    thumbnail_score=thumb_score,
                )
            )
    return frames


def build_contact_sheet(
    image_paths: List[Path],
    output_path: Path,
    columns: int = 3,
    thumb_width: int = 360,
) -> Optional[Path]:
    """Assemble extracted preview frames into a quick visual contact sheet for review."""
    valid = [p for p in image_paths if p.exists()]
    if not valid:
        return None

    thumbs: List[Image.Image] = []
    for p in valid:
        with Image.open(p) as im:
            im = im.convert("RGB")
            ratio = thumb_width / float(im.width)
            h = max(1, int(im.height * ratio))
            thumbs.append(im.resize((thumb_width, h), Image.Resampling.LANCZOS))

    cols = max(1, min(columns, len(thumbs)))
    rows = (len(thumbs) + cols - 1) // cols
    cell_h = max(im.height for im in thumbs)
    pad = 12
    sheet = Image.new(
        "RGB",
        (cols * thumb_width + (cols + 1) * pad, rows * cell_h + (rows + 1) * pad),
        (18, 20, 26),
    )

    for idx, im in enumerate(thumbs):
        r, c = divmod(idx, cols)
        x = pad + c * (thumb_width + pad)
        y = pad + r * (cell_h + pad) + (cell_h - im.height) // 2
        sheet.paste(im, (x, y))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(output_path, quality=90)
    return output_path.resolve()


def scan_footage_directory(
    footage_dir: Path,
    workspace_output_dir: Path,
    samples_per_video: int = 4,
    recursive: bool = True,
) -> dict:
    """Scan a footage folder (read-only), extract previews, and recommend top Thumbnails."""
    root = footage_dir.resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Thư mục footage không tồn tại: {root}")

    out_dir = workspace_output_dir.resolve()
    # Guard: never write preview/manifest artifacts inside the raw footage folder
    if root == out_dir or root in out_dir.parents:
        raise ValueError(
            "Thư mục output xem trước phải nằm NGOÀI thư mục footage gốc để bảo toàn nguyên liệu."
        )

    previews_dir = out_dir / "previews"
    previews_dir.mkdir(parents=True, exist_ok=True)

    iterator = root.rglob("*") if recursive else root.glob("*")
    media_files = sorted(
        p
        for p in iterator
        if p.is_file() and p.suffix.lower() in (VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS)
    )

    assets: List[MediaAssetInfo] = []
    all_candidates: List[dict] = []

    for fpath in media_files:
        asset = probe_media_file(fpath)
        if asset.kind == "video":
            asset.preview_frames = extract_preview_frames(
                fpath,
                previews_dir,
                duration_sec=asset.duration_sec,
                samples=samples_per_video,
            )
            for fr in asset.preview_frames:
                all_candidates.append(
                    {
                        "source_video": asset.filename,
                        "source_path": asset.path,
                        "timestamp_sec": fr.timestamp_sec,
                        "preview_image": fr.image_path,
                        "thumbnail_score": fr.thumbnail_score,
                        "sharpness": fr.sharpness_score,
                        "brightness": fr.brightness_score,
                    }
                )
        assets.append(asset)

    all_candidates.sort(key=lambda item: item["thumbnail_score"], reverse=True)
    top_thumbnails = all_candidates[:5]

    contact_sheet_path = build_contact_sheet(
        [Path(c["preview_image"]) for c in all_candidates[:12]],
        out_dir / "contact_sheet.jpg",
    )

    manifest = {
        "footage_root": str(root),
        "total_files": len(assets),
        "videos": sum(1 for a in assets if a.kind == "video"),
        "audios": sum(1 for a in assets if a.kind == "audio"),
        "images": sum(1 for a in assets if a.kind == "image"),
        "total_video_duration_sec": round(
            sum(a.duration_sec for a in assets if a.kind == "video"), 2
        ),
        "contact_sheet": str(contact_sheet_path) if contact_sheet_path else None,
        "recommended_thumbnails": top_thumbnails,
        "assets": [asdict(a) for a in assets],
    }

    manifest_path = out_dir / "footage_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    manifest["manifest_path"] = str(manifest_path)
    return manifest
