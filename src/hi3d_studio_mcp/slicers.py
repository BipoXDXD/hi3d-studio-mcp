"""Cross-OS 3D-printing slicer discovery and handoff (Bambu Studio, OrcaSlicer, PrusaSlicer, etc.)."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from hi3d_studio_mcp.protocol import ToolError

SLICER_CATALOG: dict[str, tuple[str, ...]] = {
    "bambu_studio": ("BambuStudio.app", "Bambu Studio.app"),
    "orca_slicer": ("OrcaSlicer.app", "Orca Slicer.app"),
    "prusa_slicer": ("PrusaSlicer.app", "Original Prusa Drivers/PrusaSlicer.app"),
    "creality_print": ("Creality Print.app", "CrealityPrint.app"),
    "elegoo_slicer": ("ElegooSlicer.app", "Elegoo Slicer.app"),
    "snapmaker": ("Snapmaker Orca.app", "Snapmaker Luban.app"),
    "cura": ("UltiMaker Cura.app", "Ultimaker Cura.app"),
}

LINUX_SLICER_BINS: dict[str, tuple[str, ...]] = {
    "bambu_studio": ("bambu-studio", "BambuStudio"),
    "orca_slicer": ("orca-slicer", "OrcaSlicer"),
    "prusa_slicer": ("prusa-slicer", "PrusaSlicer"),
    "creality_print": ("creality-print", "CrealityPrint"),
    "elegoo_slicer": ("elegoo-slicer", "ElegooSlicer"),
    "snapmaker": ("snapmaker-orca", "snapmaker-luban"),
    "cura": ("cura", "UltiMaker-Cura"),
}

WINDOWS_SLICER_PATHS: dict[str, tuple[str, ...]] = {
    "bambu_studio": (
        "Bambu Studio/bambu-studio.exe",
        "Bambu Studio/BambuStudio.exe",
    ),
    "orca_slicer": (
        "OrcaSlicer/orca-slicer.exe",
        "OrcaSlicer/OrcaSlicer.exe",
    ),
    "prusa_slicer": (
        "Prusa3D/PrusaSlicer/prusa-slicer.exe",
    ),
    "creality_print": (
        "Creality/Creality Print/CrealityPrint.exe",
        "Creality Print/CrealityPrint.exe",
    ),
    "elegoo_slicer": (
        "ElegooSlicer/elegoo-slicer.exe",
    ),
    "snapmaker": (
        "Snapmaker Orca/snapmaker-orca.exe",
        "Snapmaker Luban/Snapmaker Luban.exe",
    ),
    "cura": (
        "UltiMaker Cura/UltiMaker-Cura.exe",
        "Ultimaker Cura/Cura.exe",
    ),
}

APP_SEARCH_DIRS = (
    Path("/Applications"),
    Path.home() / "Applications",
)


def _windows_search_dirs() -> tuple[Path, ...]:
    dirs: list[Path] = []
    for env_var in ("ProgramFiles", "ProgramFiles(x86)"):
        val = os.environ.get(env_var)
        if val:
            dirs.append(Path(val))
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        dirs.append(Path(local_app_data) / "Programs")
    return tuple(dirs)


def detect_installed_slicers(search_dirs: tuple[Path, ...] | None = None) -> list[dict[str, str]]:
    """Return installed 3D printing slicers in priority order across macOS, Linux, and Windows."""
    found: list[dict[str, str]] = []

    if sys.platform == "darwin":
        dirs = search_dirs if search_dirs is not None else APP_SEARCH_DIRS
        for key, app_names in SLICER_CATALOG.items():
            for base in dirs:
                if not base.is_dir():
                    continue
                matched = None
                for app_name in app_names:
                    cand = base / app_name
                    if cand.exists():
                        matched = cand
                        break
                if matched is not None:
                    found.append({"id": key, "name": matched.stem, "app_path": str(matched)})
                    break
        return found

    if sys.platform == "win32":
        dirs = search_dirs if search_dirs is not None else _windows_search_dirs()
        for key, rel_paths in WINDOWS_SLICER_PATHS.items():
            matched: Path | None = None
            for base in dirs:
                if not base.is_dir():
                    continue
                for rel in rel_paths:
                    cand = base / rel
                    if cand.is_file():
                        matched = cand
                        break
                if matched is not None:
                    break
            if matched is None:
                for bin_name in LINUX_SLICER_BINS.get(key, ()):
                    hit = shutil.which(bin_name)
                    if hit:
                        matched = Path(hit)
                        break
            if matched is not None:
                found.append({"id": key, "name": matched.stem, "app_path": str(matched)})
        return found

    # Linux and other POSIX systems: discover slicers via PATH (and optional search_dirs)
    for key, bin_names in LINUX_SLICER_BINS.items():
        matched_path: str | None = None
        for bin_name in bin_names:
            hit = shutil.which(bin_name)
            if hit:
                matched_path = hit
                break
        if matched_path is None and search_dirs:
            for base in search_dirs:
                if not base.is_dir():
                    continue
                for bin_name in bin_names:
                    cand = base / bin_name
                    if cand.is_file() and os.access(cand, os.X_OK):
                        matched_path = str(cand)
                        break
                if matched_path:
                    break
        if matched_path is not None:
            found.append({"id": key, "name": Path(matched_path).stem, "app_path": matched_path})
    return found


def open_in_slicer(
    file_path: str | Path,
    *,
    slicer: str = "auto",
    search_dirs: tuple[Path, ...] | None = None,
) -> dict[str, Any]:
    """Open an exported `.3mf` or `.stl` directly in a detected 3D slicer."""
    target = Path(file_path).resolve()
    if not target.is_file():
        raise ToolError(f"File to send to slicer does not exist: {target}")

    installed = detect_installed_slicers(search_dirs=search_dirs)
    if not installed:
        if sys.platform == "win32" and (not slicer or slicer == "auto") and hasattr(os, "startfile"):
            try:
                os.startfile(str(target))  # type: ignore[attr-defined]
                return {
                    "launched": True,
                    "slicer": {"id": "default", "name": "Windows default handler", "app_path": "os.startfile"},
                    "file": str(target),
                    "installed_slicers": installed,
                }
            except OSError as exc:
                raise ToolError(f"Failed to open {target} with default Windows slicer: {exc}") from exc
        raise ToolError(
            "No supported 3D slicer found (checked Bambu Studio, OrcaSlicer, PrusaSlicer, "
            "Creality Print, ElegooSlicer, Snapmaker, UltiMaker Cura). "
            f"Exported file is ready at: {target}"
        )

    chosen = installed[0]
    if slicer and slicer != "auto":
        key = slicer.lower().strip()
        match = next((s for s in installed if s["id"] == key or s["name"].lower() == key), None)
        if match is None:
            avail = ", ".join(s["id"] for s in installed)
            raise ToolError(f"Slicer '{slicer}' is not installed. Available slicers: {avail}")
        chosen = match

    if sys.platform == "darwin":
        proc = subprocess.run(
            ["/usr/bin/open", "-a", chosen["app_path"], str(target)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            raise ToolError(f"Failed to launch {chosen['name']}: {proc.stderr.strip()}")
    elif sys.platform == "win32":
        try:
            if (not slicer or slicer == "auto") and hasattr(os, "startfile"):
                os.startfile(str(target))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(
                    [chosen["app_path"], str(target)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except OSError as exc:
            raise ToolError(f"Failed to launch {chosen['name']}: {exc}") from exc
    else:
        try:
            subprocess.Popen(
                [chosen["app_path"], str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            raise ToolError(f"Failed to launch {chosen['name']}: {exc}") from exc

    return {
        "launched": True,
        "slicer": chosen,
        "file": str(target),
        "installed_slicers": installed,
    }
