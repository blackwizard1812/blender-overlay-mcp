#!/usr/bin/env python3
"""Build script to package blender_overlay_addon into a clean Blender-installable ZIP.

Excludes all development caches, bytecodes, and hidden files.
Produces:
  dist/blender_overlay_addon.zip
"""

import os
import re
import sys
import zipfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SOURCE_DIR = BASE_DIR / "blender_overlay_addon"
DIST_DIR = BASE_DIR / "dist"
OUTPUT_ZIP = DIST_DIR / "blender_overlay_addon.zip"

EXCLUDE_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".git",
}

EXCLUDE_EXTENSIONS = {
    ".pyc",
    ".pyo",
    ".pyd",
    ".swp",
    ".bak",
}

EXCLUDE_FILES = {
    ".DS_Store",
    "Thumbs.db",
}

def get_addon_version() -> str:
    init_file = SOURCE_DIR / "__init__.py"
    if not init_file.exists():
        return "1.0.0"
    content = init_file.read_text(encoding="utf-8")
    match = re.search(r"\"version\":\s*\(([^)]+)\)", content)
    if match:
        parts = [p.strip() for p in match.group(1).split(",")]
        return ".".join(parts)
    return "1.0.0"

def build_addon_zip() -> None:
    if not SOURCE_DIR.exists():
        print(f"Error: Source directory not found: {SOURCE_DIR}", file=sys.stderr)
        sys.exit(1)

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    version = get_addon_version()
    print(f"Building Blender Overlay Addon ZIP (v{version})...")

    files_added = 0
    with zipfile.ZipFile(OUTPUT_ZIP, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(SOURCE_DIR):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS and not d.startswith(".")]

            for file in sorted(files):
                file_path = Path(root) / file
                suffix = file_path.suffix.lower()

                if suffix in EXCLUDE_EXTENSIONS or file in EXCLUDE_FILES or file.startswith("."):
                    continue

                arcname = file_path.relative_to(BASE_DIR)
                zf.write(file_path, arcname=str(arcname))
                files_added += 1
                print(f"  + {arcname}")

        license_path = BASE_DIR / "LICENSE"
        if license_path.exists():
            arcname = Path("blender_overlay_addon") / "LICENSE"
            zf.write(license_path, arcname=str(arcname))
            files_added += 1
            print(f"  + {arcname}")

    zip_size_kb = OUTPUT_ZIP.stat().st_size / 1024
    print()
    print(f"Success! Created {OUTPUT_ZIP} ({zip_size_kb:.1f} KB, {files_added} files).")
    print("Install via Blender: Edit > Preferences > Add-ons > Install from Disk...")

if __name__ == "__main__":
    build_addon_zip()
