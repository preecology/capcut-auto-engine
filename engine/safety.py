"""Safety guardrails, process lock checks, and backup/restore for CapCut PC drafts.

Enforces the 4 mandatory safety principles:
1. Offline local JSON only — NEVER launch CapCut, NEVER use UI automation (mouse/keyboard),
   NEVER send network requests to CapCut servers.
2. Never overwrite an open CapCut PC project — detect running CapCut process before writing.
3. Never modify or delete original raw footage files.
4. Always back up the draft folder and root_meta_info.json before writing changes.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional

FORBIDDEN_AUTOMATION_MODULES = (
    "uiautomation",
    "comtypes",
    "pyautogui",
    "pynput",
    "pycapcut.jianying_controller",
)


class SafetyViolationError(RuntimeError):
    """Raised when an operation violates offline/read-only/CapCut-closed guardrails."""


def enforce_offline_json_only_guard() -> None:
    """Ensure no GUI automation / screen-control module has been loaded in this process."""
    loaded = [m for m in FORBIDDEN_AUTOMATION_MODULES if m in sys.modules]
    if loaded:
        raise SafetyViolationError(
            f"Phát hiện module điều khiển UI bị cấm trong tiến trình: {', '.join(loaded)}. "
            "Engine chỉ cho phép đọc/ghi file JSON cục bộ."
        )


def is_capcut_running() -> bool:
    """Read-only check whether CapCut PC is currently running on Windows/macOS/Linux.

    Never starts, terminates, or interacts with the CapCut application.
    """
    system = platform.system().lower()
    try:
        if system == "windows":
            res = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq CapCut.exe", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                check=False,
            )
            return "capcut.exe" in res.stdout.lower()
        elif system == "darwin":
            res = subprocess.run(
                ["pgrep", "-ix", "CapCut"],
                capture_output=True,
                text=True,
                check=False,
            )
            return res.returncode == 0
        else:
            res = subprocess.run(
                ["pgrep", "-if", "capcut\\.exe|capcut-desktop"],
                capture_output=True,
                text=True,
                check=False,
            )
            return res.returncode == 0
    except FileNotFoundError:
        return False


def assert_capcut_closed(allow_if_running: bool = False) -> None:
    """Abort write operations if CapCut PC is open to prevent JSON conflicts."""
    if not allow_if_running and is_capcut_running():
        raise SafetyViolationError(
            "CapCut PC đang mở! Hãy đóng hoàn toàn CapCut PC trước khi ghi file dự án JSON "
            "để tránh xung đột dữ liệu (hoặc tạo phiên bản mới _v2, _v3 sau khi đóng app)."
        )


def assert_not_in_protected_dir(
    target_path: Path, protected_dirs: Iterable[Path]
) -> None:
    """Prevent any write/delete inside user-protected raw footage directories."""
    target = target_path.resolve()
    for pdir in protected_dirs:
        p = pdir.resolve()
        if target == p or p in target.parents:
            raise SafetyViolationError(
                f"Bị chặn ghi/xóa vào thư mục nguyên liệu gốc được bảo vệ: {p} (đích: {target})"
            )


def backup_draft_and_root_meta(
    drafts_root: Path,
    draft_name: Optional[str] = None,
    backup_root: Optional[Path] = None,
    reason: str = "auto",
) -> dict:
    """Back up root_meta_info.json and (if existing) the target draft directory.

    Backups are timestamped and stored under `<drafts_root>/_engine_backups/` by default
    (ignored by CapCut because it lacks draft_content.json, or can be placed elsewhere).
    """
    drafts = drafts_root.resolve()
    if not drafts.exists():
        raise FileNotFoundError(f"Không tìm thấy thư mục CapCut Drafts: {drafts}")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
    safe_label = (draft_name or "root_only").replace(" ", "_")
    base_backup_dir = (
        backup_root.resolve()
        if backup_root is not None
        else drafts / "_engine_backups"
    )
    snap_dir = base_backup_dir / f"{ts}_{safe_label}_{reason}"
    snap_dir.mkdir(parents=True, exist_ok=True)

    manifest: Dict[str, object] = {
        "timestamp": ts,
        "reason": reason,
        "drafts_root": str(drafts),
        "draft_name": draft_name,
        "backup_dir": str(snap_dir),
        "backed_up_root_meta": False,
        "backed_up_draft": False,
    }

    root_meta = drafts / "root_meta_info.json"
    if root_meta.exists() and root_meta.is_file():
        shutil.copy2(root_meta, snap_dir / "root_meta_info.json")
        manifest["backed_up_root_meta"] = True

    if draft_name:
        draft_dir = drafts / draft_name
        if draft_dir.exists() and draft_dir.is_dir():
            shutil.copytree(draft_dir, snap_dir / "draft_snapshot", dirs_exist_ok=True)
            manifest["backed_up_draft"] = True

    (snap_dir / "backup_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def list_backups(
    drafts_root: Path, backup_root: Optional[Path] = None
) -> List[dict]:
    """List available backups sorted newest first."""
    base_dir = (
        backup_root.resolve()
        if backup_root is not None
        else drafts_root.resolve() / "_engine_backups"
    )
    if not base_dir.exists():
        return []

    results: List[dict] = []
    for sub in sorted(base_dir.iterdir(), reverse=True):
        mfile = sub / "backup_manifest.json"
        if sub.is_dir() and mfile.exists():
            try:
                results.append(json.loads(mfile.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                continue
    return results


def restore_backup(
    backup_dir: Path,
    restore_root_meta: bool = True,
    allow_if_running: bool = False,
) -> dict:
    """Restore a previously backed-up draft and/or root_meta_info.json in one step."""
    enforce_offline_json_only_guard()
    assert_capcut_closed(allow_if_running=allow_if_running)

    snap = backup_dir.resolve()
    mfile = snap / "backup_manifest.json"
    if not mfile.exists():
        raise FileNotFoundError(f"Không tìm thấy backup_manifest.json trong {snap}")

    manifest = json.loads(mfile.read_text(encoding="utf-8"))
    drafts_root = Path(manifest["drafts_root"])
    draft_name = manifest.get("draft_name")

    restored: Dict[str, object] = {
        "backup_dir": str(snap),
        "drafts_root": str(drafts_root),
        "draft_name": draft_name,
        "restored_root_meta": False,
        "restored_draft": False,
    }

    root_meta_bak = snap / "root_meta_info.json"
    if restore_root_meta and root_meta_bak.exists():
        shutil.copy2(root_meta_bak, drafts_root / "root_meta_info.json")
        restored["restored_root_meta"] = True

    draft_bak = snap / "draft_snapshot"
    if draft_name and draft_bak.exists():
        target_draft = drafts_root / draft_name
        if target_draft.exists():
            shutil.rmtree(target_draft)
        shutil.copytree(draft_bak, target_draft)
        restored["restored_draft"] = True

    return restored


def audit_environment() -> dict:
    """Run a clean diagnostic check of local tools and packages without side effects."""
    import importlib
    from importlib import metadata as importlib_metadata

    def _pkg_version(import_name: str, dist_name: Optional[str] = None) -> Optional[str]:
        try:
            mod = importlib.import_module(import_name)
        except Exception:
            return None
        try:
            return importlib_metadata.version(dist_name or import_name)
        except importlib_metadata.PackageNotFoundError:
            return getattr(mod, "__version__", "installed")

    ffmpeg_ok = shutil.which("ffmpeg") is not None
    ffprobe_ok = shutil.which("ffprobe") is not None

    return {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "in_venv": sys.prefix != sys.base_prefix,
        "ffmpeg": ffmpeg_ok,
        "ffprobe": ffprobe_ok,
        "capcut_running": is_capcut_running(),
        "packages": {
            "pycapcut": _pkg_version("pycapcut", "pycapcut"),
            "pymediainfo": _pkg_version("pymediainfo", "pymediainfo"),
            "Pillow": _pkg_version("PIL", "Pillow"),
            "imageio": _pkg_version("imageio", "imageio"),
            "numpy": _pkg_version("numpy", "numpy"),
            "scipy": _pkg_version("scipy", "scipy"),
            "soundfile": _pkg_version("soundfile", "soundfile"),
            "vieneu (optional)": _pkg_version("vieneu", "vieneu"),
        },
        "forbidden_ui_modules_loaded": [
            m for m in FORBIDDEN_AUTOMATION_MODULES if m in sys.modules
        ],
    }
