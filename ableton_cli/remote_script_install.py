"""Find Live's User Library and install its Remote Script."""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

EXPECTED_REMOTE_SCRIPT_VERSION = "1.9.0"
REMOTE_SCRIPT_FOLDER_NAME = "AbletonMCP"
BUNDLED_SCRIPT = (
    Path(__file__).resolve().parents[1] / "AbletonMCP_Remote_Script" / "__init__.py"
)


def _live_version_key(live_dir: Path) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", live_dir.name)]


def _live_preference_dirs() -> list[Path]:
    """Ableton preference folders (``…/Ableton/Live x.x.x``), newest first."""
    home = Path.home()
    bases: list[Path] = []

    if sys.platform == "darwin":
        bases.append(home / "Library" / "Preferences" / "Ableton")
    elif sys.platform == "win32":
        roaming = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        bases.append(roaming / "Ableton")
    else:
        bases.append(home / ".config" / "ableton")
        bases.append(home / ".local" / "share" / "Ableton")

    dirs: list[Path] = []
    for base in bases:
        if base.exists():
            dirs.extend(d for d in base.glob("Live *") if d.is_dir())
    return sorted(dirs, key=_live_version_key, reverse=True)


def _user_library_from_library_cfg(cfg: Path) -> Path | None:
    """Best-effort read of the (relocatable) User Library path from Library.cfg.

    Live 10–12 store it under <UserLibrary><LibraryProject> as
    <ProjectPath Value="…parent dir"/> + <ProjectName Value="User Library"/>;
    the library folder is their join. Unknown layouts fall back to any
    absolute existing-directory value found inside the UserLibrary block.
    """
    try:
        root = ET.parse(cfg).getroot()
    except (ET.ParseError, OSError):
        return None
    for elem in root.iter():
        if "userlibrary" not in elem.tag.lower():
            continue
        project_path = project_name = None
        fallback: Path | None = None
        for sub in elem.iter():
            value = sub.attrib.get("Value")
            if value is None:
                continue
            tag = sub.tag.lower()
            if "projectpath" in tag:
                project_path = value
            elif "projectname" in tag:
                project_name = value
            elif fallback is None:
                p = Path(value).expanduser()
                if p.is_absolute() and p.is_dir():
                    fallback = p
        if project_path and project_name:
            candidate = Path(project_path).expanduser() / project_name
            if candidate.is_dir():
                return candidate
        if fallback is not None:
            return fallback
    return None


def discover_user_library_remote_script_dirs() -> list[Path]:
    """Find ``<User Library>/Remote Scripts`` dirs — where Live (≥10.1.13)
    actually loads third-party control surface scripts from.

    Reads the configured User Library location from each installed Live
    version's Library.cfg, then falls back to the platform defaults. Only
    libraries that already exist are returned, so the installer never invents
    profile folders for Live versions that aren't installed.
    """
    home = Path.home()
    libraries: list[Path] = []

    for pref_dir in _live_preference_dirs():
        for cfg in (pref_dir / "Library.cfg", pref_dir / "Preferences" / "Library.cfg"):
            if cfg.is_file():
                lib = _user_library_from_library_cfg(cfg)
                if lib is not None:
                    libraries.append(lib)

    default_libraries = [
        home / "Music" / "Ableton" / "User Library",
        home / "Documents" / "Ableton" / "User Library",
    ]
    libraries.extend(lib for lib in default_libraries if lib.is_dir())

    seen: set[str] = set()
    unique: list[Path] = []
    for lib in libraries:
        target = lib / "Remote Scripts"
        key = str(target)
        if key not in seen:
            seen.add(key)
            unique.append(target)
    return unique


def install_remote_script(target: Path, *, force: bool = False) -> dict:
    """Install the script, preserving existing versions until explicitly replaced."""
    dest = target.expanduser() / REMOTE_SCRIPT_FOLDER_NAME / "__init__.py"
    dest.parent.mkdir(parents=True, exist_ok=True)
    source = BUNDLED_SCRIPT.read_bytes()
    status, backup = "installed", None
    try:
        existing = dest.read_bytes()
    except FileNotFoundError:
        existing = None
    if existing is not None:
        if existing == source:
            status = "unchanged"
        else:
            if not force:
                raise FileExistsError(
                    f"{dest} already contains a different script. "
                    "Rerun with --force to back it up and replace it."
                )
            backup = dest.with_suffix(f".py.{time.time_ns()}.bak")
            shutil.copy2(dest, backup)
            status = "updated"

    if status != "unchanged":
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as staged:
            staged_path = Path(staged.name)
            try:
                staged.write(source)
                staged.close()
                staged_path.replace(dest)
            finally:
                staged.close()
                staged_path.unlink(missing_ok=True)
    return {
        "path": str(dest),
        "status": status,
        "script_version": EXPECTED_REMOTE_SCRIPT_VERSION,
        "backup": str(backup) if backup else None,
    }
