#!/usr/bin/env python3
"""Organize RAW test images and generate reference sidecar files.

Usage:
    python3 scripts/organize_test_data.py [--force] [--dry-run]

This script:
  1. Detects Make/Model from RAW files using exiftool
  2. Moves files to test_data/<Make>/<Model>/<Filename>.<ext>
  3. Creates test_fixtures/<Make>/<Model>/<Filename>/ directories
  4. Generates reference sidecars: exiftool.json, file_identify.txt,
     libraw_identify.txt (optional), dcraw_identify.txt (optional)
  5. Auto-generates expected.json from exiftool output (unless --force,
     existing manually-verified expected.json files are not overwritten)

Run from the project root (or the rawshift-test-fixtures repo root).
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEST_DATA_DIR = PROJECT_ROOT / "test_data"
TEST_FIXTURES_DIR = PROJECT_ROOT / "test_fixtures"

RAW_EXTENSIONS = {".ARW", ".CR2", ".CR3", ".NEF", ".DNG", ".ORF", ".RW2", ".RAF", ".CRW"}

# Map exiftool ExifByteOrder string → short form used in expected.json
BYTE_ORDER_MAP = {
    "Little-endian (Intel, II)": "LE",
    "Big-endian (Motorola, MM)": "BE",
}

# Map exiftool Compression string → TIFF compression tag value
COMPRESSION_MAP = {
    "Uncompressed": 1,
    "JPEG": 7,
    "JPEG (old-style)": 6,
    "Lossless JPEG": 34892,  # DNG LinearRaw often uses this tag value
    "JPEG 2000": 34712,
    "Nikon Compressed": 34713,
    "Sony ARW Compressed": 32767,
}

# Map exiftool PhotometricInterpretation string → TIFF tag value
PHOTOMETRIC_MAP = {
    "Color Filter Array": 32803,
    "Linear Raw": 34892,
    "RGB": 2,
    "BlackIsZero": 1,
    "WhiteIsZero": 0,
    "YCbCr": 6,
}


# ---------------------------------------------------------------------------
# Tool validation
# ---------------------------------------------------------------------------


def check_tools():
    """Check required and optional tools are available."""
    missing_required = []
    missing_optional = []

    for tool in ("exiftool", "file"):
        if not shutil.which(tool):
            missing_required.append(tool)

    for tool in ("raw-identify", "dcraw"):
        if not shutil.which(tool):
            missing_optional.append(tool)

    if missing_required:
        print(
            f"ERROR: Required tools not found: {', '.join(missing_required)}",
            file=sys.stderr,
        )
        print("Install them and retry.", file=sys.stderr)
        sys.exit(1)

    if missing_optional:
        print(
            f"WARNING: Optional tools not found (sidecars will be skipped): "
            f"{', '.join(missing_optional)}"
        )


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


def sanitize(name: str) -> str:
    """Sanitize directory names (strip, replace spaces/slashes)."""
    return name.strip().replace(" ", "_").replace("/", "-")


def parse_int_or_none(val) -> Optional[int]:
    """Parse an int from various exiftool value types."""
    if val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    if isinstance(val, str):
        try:
            return int(val.split()[0])
        except (ValueError, IndexError):
            return None
    return None


def parse_int_list(val) -> Optional[List[int]]:
    """Parse a space/comma-separated string or list into a list of ints."""
    if val is None:
        return None
    if isinstance(val, list):
        try:
            return [int(v) for v in val]
        except (ValueError, TypeError):
            return None
    if isinstance(val, (int, float)):
        return [int(val)]
    if isinstance(val, str):
        try:
            parts = val.replace(",", " ").split()
            return [int(p) for p in parts]
        except ValueError:
            return None
    return None


def parse_uint64_list(val) -> Optional[List[int]]:
    """Parse strip offsets/byte counts into a list of u64-compatible ints."""
    result = parse_int_list(val)
    if result is None:
        return None
    return [abs(v) for v in result]


# ---------------------------------------------------------------------------
# Sidecar generation
# ---------------------------------------------------------------------------


def run_exiftool_dump(src_file: Path, dest_dir: Path, dry_run: bool):
    """Generate full exiftool JSON dump."""
    dest_file = dest_dir / "exiftool.json"
    if dry_run:
        print(f"    [dry-run] would write {dest_file.relative_to(PROJECT_ROOT)}")
        return
    # File system tags (paths, dates, permissions) describe this machine, not the image.
    cmd = ["exiftool", "-j", "-g", "-struct", "-FileName", "-all", "--Directory", "--FilePermissions",
           "--FileModifyDate", "--FileAccessDate", "--FileInodeChangeDate",
           str(src_file.relative_to(PROJECT_ROOT))]
    with open(dest_file, "w") as f:
        subprocess.run(cmd, stdout=f, check=True, cwd=PROJECT_ROOT)


def run_file_identify(src_file: Path, dest_dir: Path, dry_run: bool):
    """Generate file(1) MIME type + encoding identification."""
    dest_file = dest_dir / "file_identify.txt"
    if dry_run:
        print(f"    [dry-run] would write {dest_file.relative_to(PROJECT_ROOT)}")
        return
    cmd = ["file", "--mime-type", "--mime-encoding", str(src_file.relative_to(PROJECT_ROOT))]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=PROJECT_ROOT)
    dest_file.write_text(result.stdout)


def run_libraw_identify(src_file: Path, dest_dir: Path, dry_run: bool):
    """Generate raw-identify verbose output (optional)."""
    if not shutil.which("raw-identify"):
        return
    dest_file = dest_dir / "libraw_identify.txt"
    if dry_run:
        print(f"    [dry-run] would write {dest_file.relative_to(PROJECT_ROOT)}")
        return
    cmd = ["raw-identify", "-v", str(src_file)]
    with open(dest_file, "w") as f:
        subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, check=False)


def run_dcraw_identify(src_file: Path, dest_dir: Path, dry_run: bool):
    """Generate dcraw identification output (optional)."""
    if not shutil.which("dcraw"):
        return
    dest_file = dest_dir / "dcraw_identify.txt"
    if dry_run:
        print(f"    [dry-run] would write {dest_file.relative_to(PROJECT_ROOT)}")
        return
    cmd = ["dcraw", "-i", "-v", str(src_file)]
    with open(dest_file, "w") as f:
        subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, check=False)


# ---------------------------------------------------------------------------
# expected.json auto-generation
# ---------------------------------------------------------------------------


def _flatten_exiftool(data: dict) -> dict:
    """Flatten grouped exiftool output into a single dict of tag->value."""
    flat = {}
    for group_val in data.values():
        if isinstance(group_val, dict):
            flat.update(group_val)
    return flat


def generate_expected_json(
    exiftool_json_path: Path,
    raw_file_path: Path,
    dest_dir: Path,
    force: bool,
    dry_run: bool,
):
    """Derive expected.json from exiftool.json.

    Skips if expected.json already exists without a _generated flag
    (indicating it was manually verified), unless --force is passed.
    """
    dest_file = dest_dir / "expected.json"

    # Skip if manually verified (no _generated flag) and not forcing
    if dest_file.exists() and not force:
        try:
            existing = json.loads(dest_file.read_text())
            if not existing.get("_generated", False):
                print(
                    f"    Skipping expected.json (manually verified — use --force to regenerate)"
                )
                return
        except (json.JSONDecodeError, OSError):
            pass

    try:
        raw_data = json.loads(exiftool_json_path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        print(f"    WARNING: Could not read {exiftool_json_path.name}: {e}")
        return

    if not raw_data or not isinstance(raw_data, list):
        print(f"    WARNING: Unexpected exiftool.json format, skipping expected.json")
        return

    tags = _flatten_exiftool(raw_data[0])
    derived = {}
    null_fields = []

    def set_field(path: str, value):
        """Set a nested field (dot-separated) in the derived dict."""
        keys = path.split(".")
        d = derived
        for k in keys[:-1]:
            d = d.setdefault(k, {})
        if value is not None:
            d[keys[-1]] = value
        else:
            d[keys[-1]] = None
            null_fields.append(path)

    # File info
    set_field("file_name", tags.get("FileName") or raw_file_path.name)
    set_field("file_size", raw_file_path.stat().st_size)

    # Structure
    byte_order_raw = tags.get("ExifByteOrder", "")
    byte_order = BYTE_ORDER_MAP.get(byte_order_raw)
    if byte_order is None and byte_order_raw:
        # Try to guess from the raw string
        byte_order = "LE" if "Intel" in byte_order_raw or "II" in byte_order_raw else "BE"
    set_field("structure.byte_order", byte_order or "LE")
    set_field("structure.is_big_tiff", False)
    set_field("structure.ifd_count", None)  # Requires manual verification

    # Primary raw frame dimensions
    # exiftool reports ImageWidth/ImageHeight at the IFD0 level; for sub-IFDs
    # this is usually the full-res raw width. Use ExifImageWidth if present.
    width = parse_int_or_none(tags.get("ExifImageWidth") or tags.get("ImageWidth"))
    height = parse_int_or_none(tags.get("ExifImageHeight") or tags.get("ImageHeight"))
    set_field("primary_raw_frame.width", width)
    set_field("primary_raw_frame.height", height)

    bits = parse_int_or_none(tags.get("BitsPerSample"))
    set_field("primary_raw_frame.bit_depth", bits)

    compression_str = tags.get("Compression", "")
    compression_code = COMPRESSION_MAP.get(compression_str)
    set_field("primary_raw_frame.compression", compression_code)

    photo_str = tags.get("PhotometricInterpretation", "")
    photo_code = PHOTOMETRIC_MAP.get(photo_str)
    set_field("primary_raw_frame.photometric_interp", photo_code)

    cfa = parse_int_list(tags.get("CFAPattern2") or tags.get("CFAPattern"))
    set_field("primary_raw_frame.cfa_pattern", cfa)

    cfa_dim = parse_int_list(tags.get("CFARepeatPatternDim"))
    set_field("primary_raw_frame.cfa_pattern_dim", cfa_dim)

    # Strip data
    strip_offsets = parse_uint64_list(tags.get("StripOffsets"))
    strip_counts = parse_uint64_list(tags.get("StripByteCounts"))
    if strip_offsets and strip_counts:
        derived["strip_data"] = {
            "strip_offsets": strip_offsets,
            "strip_byte_counts": strip_counts,
        }
    else:
        derived["strip_data"] = None

    # Tile data
    tile_w = parse_int_or_none(tags.get("TileWidth"))
    tile_h = parse_int_or_none(tags.get("TileLength"))
    if tile_w and tile_h:
        derived["tile_data"] = {"tile_width": tile_w, "tile_length": tile_h}
    else:
        derived["tile_data"] = None

    # Camera info
    make = tags.get("Make", "").strip()
    model = tags.get("Model", "").strip()
    raw_file_type = tags.get("SonyRawFileType") or tags.get("RawFileType")
    if make or model:
        derived["camera_info"] = {
            "make": make or None,
            "model": model or None,
            "raw_file_type": str(raw_file_type) if raw_file_type else None,
        }
    else:
        derived["camera_info"] = None

    # Crop info
    crop_origin = parse_int_list(tags.get("DefaultCropOrigin"))
    crop_size = parse_int_list(tags.get("DefaultCropSize"))
    if crop_origin and crop_size:
        derived["crop_info"] = {
            "default_crop_origin": crop_origin,
            "default_crop_size": crop_size,
        }
    else:
        derived["crop_info"] = None

    # Levels
    black = parse_int_list(tags.get("BlackLevel"))
    white = parse_int_or_none(tags.get("WhiteLevel"))
    if black is not None and white is not None:
        derived["levels"] = {
            "black_level": [b & 0xFFFF for b in black],
            "white_level": white & 0xFFFF,
        }
    else:
        derived["levels"] = None

    # Provenance flags
    derived["_generated"] = True
    derived["_source"] = "exiftool"

    if dry_run:
        print(
            f"    [dry-run] would write expected.json "
            f"({len(null_fields)} null fields: {', '.join(null_fields) or 'none'})"
        )
        return

    dest_file.write_text(json.dumps(derived, indent=2))
    if null_fields:
        print(
            f"    expected.json written ({len(null_fields)} null fields requiring manual review: "
            f"{', '.join(null_fields)})"
        )
    else:
        print(f"    expected.json written (all fields derived)")


# ---------------------------------------------------------------------------
# RAW file processing
# ---------------------------------------------------------------------------


def get_raw_metadata(file_path: Path) -> tuple[str, str]:
    """Extract Make and Model using exiftool."""
    try:
        cmd = ["exiftool", "-j", "-Make", "-Model", str(file_path)]
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        data = json.loads(result.stdout)
        if data:
            make = data[0].get("Make", "Unknown").strip()
            model = data[0].get("Model", "Unknown").strip()
            return make, model
    except Exception as e:
        print(f"  WARNING: Error reading metadata for {file_path}: {e}")
    return "Unknown", "Unknown"


def process_raw_file(raw_file: Path, force: bool, dry_run: bool):
    """Organize a single RAW file and generate all its sidecars."""
    print(f"Processing {raw_file.name}...")

    make, model = get_raw_metadata(raw_file)
    make_clean = sanitize(make)
    model_clean = sanitize(model)

    target_dir = TEST_DATA_DIR / make_clean / model_clean
    target_file = target_dir / raw_file.name

    if raw_file.resolve() != target_file.resolve():
        print(f"  Moving → {target_dir.relative_to(PROJECT_ROOT)}/")
        if not dry_run:
            target_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(raw_file, target_file)
        else:
            print(f"  [dry-run] would move to {target_file.relative_to(PROJECT_ROOT)}")
    else:
        print(f"  Already in correct location")

    fixture_dir = TEST_FIXTURES_DIR / make_clean / model_clean / raw_file.stem
    print(f"  Fixtures → {fixture_dir.relative_to(PROJECT_ROOT)}/")
    if not dry_run:
        fixture_dir.mkdir(parents=True, exist_ok=True)

    run_exiftool_dump(target_file, fixture_dir, dry_run)
    run_file_identify(target_file, fixture_dir, dry_run)
    run_libraw_identify(target_file, fixture_dir, dry_run)
    run_dcraw_identify(target_file, fixture_dir, dry_run)

    exiftool_json = fixture_dir / "exiftool.json"
    if exiftool_json.exists() or dry_run:
        generate_expected_json(exiftool_json, target_file, fixture_dir, force, dry_run)

    # Migrate legacy flat expected.json if it exists
    old_json = TEST_FIXTURES_DIR / f"{raw_file.stem}.json"
    if old_json.exists():
        new_json = fixture_dir / "expected.json"
        print(f"  Migrating legacy {old_json.name} → {new_json.relative_to(PROJECT_ROOT)}")
        if not dry_run:
            shutil.move(old_json, new_json)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Organize RAW test images and generate reference sidecars."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing expected.json even if manually verified",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would happen without making any changes",
    )
    args = parser.parse_args()

    check_tools()

    if not TEST_DATA_DIR.exists():
        print(f"ERROR: test_data/ directory not found: {TEST_DATA_DIR}", file=sys.stderr)
        sys.exit(1)

    raw_files = []
    for root, _, files in os.walk(TEST_DATA_DIR):
        for f in files:
            p = Path(root) / f
            if p.suffix.upper() in RAW_EXTENSIONS:
                raw_files.append(p)

    if not raw_files:
        print("No RAW files found in test_data/.")
        return

    if args.dry_run:
        print("=== DRY RUN — no changes will be made ===\n")

    for raw_file in raw_files:
        process_raw_file(raw_file, force=args.force, dry_run=args.dry_run)

    print("\nDone.")
    if args.dry_run:
        print("Run without --dry-run to apply changes.")


if __name__ == "__main__":
    main()
