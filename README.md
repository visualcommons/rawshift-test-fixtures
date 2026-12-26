# rawshift-test-fixtures

Real camera image files and reference sidecar data for rawshift integration tests.

**This repo stores no binary image data in git.** Images are distributed as
per-device tarballs attached to GitHub Releases. The repo itself contains only
scripts, sidecar metadata, and documentation (always <1 MB).

## Architecture

Each camera device (Make/Model) is independently versioned and released.
The main rawshift repo pins specific device versions in `fixtures.json` and
fetches only the devices it needs.

```
Device slug:     sony-ilce-6700
Release tag:     device/sony-ilce-6700/v1
Tarball:         rawshift-fixtures-sony-ilce-6700-v1.tar.gz
```

## Structure (local, never committed)

```
test_data/
├── SONY/ILCE-6700/_JIC7790.ARW
├── SONY/ILCE-6700/_JIC7792.ARW
├── Apple/iPhone_17_Pro_Max/IMG_1347.DNG
└── ...
```

## Structure (committed to git)

```
devices.json                           # Device manifest (slug → make/model/version)
test_fixtures/
├── SONY/ILCE-6700/_JIC7790/
│   ├── expected.json                  # Source-of-truth for Rust tests
│   ├── exiftool.json                  # exiftool -j -g -struct output
│   ├── file_identify.txt             # file --mime-type --mime-encoding output
│   ├── libraw_identify.txt           # raw-identify -v output (optional)
│   └── dcraw_identify.txt            # dcraw -i -v output (optional)
└── ...
```

Every sample directory also holds a `provenance.json` (see **Policy**).

Standard-format fixtures (JPEG, PNG, etc.) are generated locally in the main
rawshift repo and are **not** distributed here.

## Policy

**What may be published**
- Only samples under CC0-1.0 or CC-BY-4.0, or your own photos released under one of them.
- Each sample needs a `provenance.json`: `source_url`, `author`, `license` (SPDX), `license_url`,
  `retrieved_at` (ISO 8601 with offset), `sha256`, `size`. An edited sample also states
  `source_sha256` and `modifications`.
- No location tags. Check serial numbers and owner names before publishing your own photos.

**Versions are immutable.** A published release is never re-uploaded or edited. Any change ships as
v(N+1); `devices.json` records each version's sha256 and marks the old one `superseded`.

**Withdrawing a sample**
- *Wrong file or metadata:* publish v(N+1), then bump the pin in rawshift. Leave the old release
  unless it is harmful.
- *Licence, privacy or takedown request*, the same day:
  1. Add the image and every tarball holding it to `withdrawn.json`:
     `{"sha256", "name", "reason", "withdrawn_at", "replaced_by"}`.
  2. Set those versions to `withdrawn` in `devices.json`, and delete their releases and tags.
  3. Publish v(N+1) without the sample, and bump the pin in rawshift.
  4. If a sidecar holds the problem data, recreate the repository: GitHub can still serve rewritten
     commits by SHA.

  rawshift's fetch script refuses withdrawn hashes and removes them from local caches.

**Fair use of GitHub**
- Publish only what a test needs: a few samples per device, each under 100 MB. No bulk mirroring,
  no Git LFS.
- Clients cache by sha256 and download a release once; CI caches on the pins.

`pack.sh` enforces provenance, licence, size, location tags, withdrawal and immutability.

## Adding a New Camera

### 1. Get the image

Source a CC0-licensed sample from:
- **raw.pixls.us** — large community collection organized by camera
- your own camera, released under CC0-1.0

### 2. Ingest the file

```bash
bash ingest.sh /path/to/NEW_FILE.ARW
```

This will:
- Copy the file to `test_data/`
- Organize into `test_data/<Make>/<Model>/` by reading EXIF metadata
- Generate sidecars in `test_fixtures/<Make>/<Model>/<stem>/`
- Update `devices.json` with the new device entry
- Auto-generate `expected.json` (marked `_generated: true`)

### 3. Review expected.json

Open `test_fixtures/<Make>/<Model>/<stem>/expected.json` and:
- Fill in any `null` fields (e.g. `structure.ifd_count` requires manual inspection)
- Remove the `_generated` flag once you've verified the values
- For Bayer images, add `decoded`: an independent decoder's name and version, `width`, `height`, and
  `sha256_u16le`, the sha256 of its unprocessed sensor array as row-major little-endian `u16`

Then record where the file came from:

```bash
python3 scripts/provenance.py write NEW_FILE.ARW --author "..." \
    --license CC0-1.0 --license-url https://creativecommons.org/publicdomain/zero/1.0/ \
    --source-url "https://..."
```

### 4. Commit and release

```bash
git add devices.json test_fixtures/
git commit -m "feat: add Nikon D850 NEF fixture"
git push

bash pack.sh nikon-d850
```

`pack.sh` will:
- Read `devices.json` for the device's Make/Model
- Create a tarball with test_data + test_fixtures for that device
- Create a GitHub Release (`device/nikon-d850/v1`) and upload the tarball
- Refuse a version that is already published
- Record the version, tarball sha256 and file list in `devices.json` (commit it)

### 5. Bump the version in rawshift

In the main rawshift repo, edit `fixtures.json`:
```json
{
  "devices": {
    "nikon-d850": { "version": 1, "sha256": "<from devices.json>", "make": "Nikon", "model": "D850" }
  }
}
```

Then fetch and test:
```bash
bash scripts/fetch_test_fixtures.sh nikon-d850
cargo test --features=experimental --test raw_decode_fixtures
```

## Updating an Existing Device

```bash
# Add more samples
bash ingest.sh /path/to/another_sony.ARW

# Review, commit, and release (version auto-increments)
git add devices.json test_fixtures/
git commit -m "feat: add third Sony ILCE-6700 sample"
git push
bash pack.sh sony-ilce-6700

# In rawshift: bump version in fixtures.json
```

## pack.sh Usage

```bash
bash pack.sh <device-slug> --dry-run      # preview files, tarball contents — no upload
bash pack.sh <device-slug>                # pack one device, auto-increment version
bash pack.sh <device-slug> --version 2    # explicit version
bash pack.sh --all                        # pack all devices
bash pack.sh --all --dry-run              # preview all devices
```

Always run `--dry-run` first to verify what will be uploaded.

## expected.json Schema

Each image's `expected.json` is the ground truth consumed by Rust integration
tests. It is auto-generated by `organize_test_data.py` from exiftool output,
then manually reviewed.

```json
{
  "file_name": "_JIC7790.ARW",
  "file_size": 41054208,
  "structure": {
    "byte_order": "LE",
    "is_big_tiff": false,
    "ifd_count": 3
  },
  "primary_raw_frame": {
    "width": 6656,
    "height": 4608,
    "bit_depth": 14,
    "compression": 7,
    "photometric_interp": 32803,
    "cfa_pattern": [0, 1, 1, 2],
    "cfa_pattern_dim": [2, 2]
  },
  "strip_data": {
    "strip_offsets": [6582272],
    "strip_byte_counts": [34469184]
  },
  "tile_data": { "tile_width": 512, "tile_length": 512 },
  "camera_info": {
    "make": "SONY",
    "model": "ILCE-6700",
    "raw_file_type": "Sony Lossless Compressed RAW 2"
  },
  "crop_info": {
    "default_crop_origin": [26, 20],
    "default_crop_size": [6192, 4128]
  },
  "levels": {
    "black_level": [512, 512, 512, 512],
    "white_level": 16383
  }
}
```

**Auto-generated fields** (from exiftool):
- `byte_order`: from `ExifByteOrder` — "LE" or "BE"
- `width`/`height`: from `ExifImageWidth`/`ExifImageHeight`
- `bit_depth`: from `BitsPerSample`
- `compression`: TIFF tag code (1=Uncompressed, 7=JPEG, 32767=Sony ARW, etc.)
- `photometric_interp`: TIFF tag code (32803=CFA, 34892=LinearRaw, 2=RGB, etc.)
- `cfa_pattern`: from `CFAPattern2` or `CFAPattern`
- `strip_data`/`tile_data`: from `StripOffsets`/`TileWidth` etc.
- `camera_info`: from `Make`/`Model`

**Manual fields** (set to `null` by generator — must fill in):
- `ifd_count`: how many IFDs and SubIFDs a TIFF-based file has, without the EXIF, GPS, and maker
  note ones. 0 for CRW, CR3, and RAF, which are not TIFF

**Files that are not TIFF, or keep a preview in IFD 0:** set `primary_raw_frame` to the sensor frame
an independent decoder reports, borders included, instead of the exiftool values. `compression` is
the raw IFD's own tag, or 0 where the format has none. X-Trans sensors have no `cfa_pattern`, since
their pattern is 6x6.

Files with `"_generated": true` have not been manually verified.

## Device Slug Convention

Derived from `<Make>/<Model>`: lowercase, replace `/` and `_` with `-`:
- `SONY/ILCE-6700` → `sony-ilce-6700`
- `Apple/iPhone_17_Pro_Max` → `apple-iphone-17-pro-max`

## Requirements

- `exiftool` and GNU `tar` (required)
- `python3` 3.11 or later (required)
- `file` (required)
- `raw-identify` / `dcraw` (optional — sidecars skipped if absent)
- `gh` CLI (required for releasing)
