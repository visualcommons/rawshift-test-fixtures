#!/usr/bin/env bash
# Ingest RAW image files into the test fixtures repo.
#
# Usage:
#   bash ingest.sh /path/to/MY_IMAGE.ARW [/path/to/ANOTHER.DNG ...]
#
# This will:
#   1. Copy each file into test_data/
#   2. Run organize_test_data.py to organize by Make/Model and generate sidecars
#   3. Update devices.json with new/updated device entries
#   4. Print the resulting expected.json files for review
#
# Then record where each file came from (pack.sh refuses to publish without it):
#   python3 scripts/provenance.py write FILE --author ... --license CC0-1.0 \
#       --license-url ... --source-url ...
#
# After ingesting, review each expected.json and remove the "_generated" flag
# once you've verified the values are correct. Then run:
#   bash pack.sh <device-slug>
#
# Requirements: exiftool, python3, file (+ optionally raw-identify, dcraw)

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEVICES_JSON="${SCRIPT_DIR}/devices.json"

if [[ $# -eq 0 ]]; then
    echo "Usage: bash ingest.sh <file> [<file> ...]"
    echo ""
    echo "Copies RAW image files into test_data/, organizes them by Make/Model,"
    echo "generates reference sidecars, and updates devices.json."
    echo ""
    echo "Supported formats: ARW, CR2, CR3, CRW, DNG, NEF, ORF, RAF, RW2"
    exit 1
fi

if ! command -v exiftool &>/dev/null; then
    echo "ERROR: exiftool is required" >&2
    exit 1
fi

mkdir -p "${SCRIPT_DIR}/test_data"

# Track ingested filenames for devices.json update
INGESTED_FILES=()

# Copy files into test_data/
for src in "$@"; do
    if [[ ! -f "$src" ]]; then
        echo "ERROR: File not found: $src" >&2
        exit 1
    fi
    name="$(basename "$src")"
    dest="${SCRIPT_DIR}/test_data/${name}"
    echo "Copying ${name} -> test_data/"
    cp "$src" "$dest"
    INGESTED_FILES+=("$dest")
done

# Organize and generate sidecars
echo ""
python3 "${SCRIPT_DIR}/scripts/organize_test_data.py"

# Update devices.json with new/updated device entries
echo ""
echo "Updating devices.json..."
python3 -c "
import json, subprocess, os, re, sys

script_dir = '${SCRIPT_DIR}'
devices_path = '${DEVICES_JSON}'
test_data_dir = os.path.join(script_dir, 'test_data')

# Load existing devices.json or create fresh
if os.path.exists(devices_path):
    with open(devices_path) as f:
        manifest = json.load(f)
else:
    manifest = {'devices': {}}

def make_slug(make, model):
    \"\"\"Derive device slug from Make/Model: lowercase, replace / and _ with -, collapse hyphens.\"\"\"
    raw = f'{make}-{model}'.lower()
    raw = raw.replace('/', '-').replace('_', '-')
    raw = re.sub(r'-+', '-', raw).strip('-')
    return raw

def get_format(filename):
    \"\"\"Get the RAW format from a filename extension.\"\"\"
    ext = os.path.splitext(filename)[1].lstrip('.').lower()
    return ext

# Scan test_data/ for all Make/Model directories
updated_slugs = set()
for make_name in sorted(os.listdir(test_data_dir)):
    make_path = os.path.join(test_data_dir, make_name)
    if not os.path.isdir(make_path) or make_name in ('standard', '.device-versions'):
        continue
    for model_name in sorted(os.listdir(make_path)):
        model_path = os.path.join(make_path, model_name)
        if not os.path.isdir(model_path):
            continue

        slug = make_slug(make_name, model_name)
        files = sorted([f for f in os.listdir(model_path) if os.path.isfile(os.path.join(model_path, f))])
        if not files:
            continue

        formats = sorted(set(get_format(f) for f in files))

        if slug in manifest['devices']:
            # Update existing entry
            dev = manifest['devices'][slug]
            dev['files'] = files
            dev['formats'] = formats
        else:
            # New device
            manifest['devices'][slug] = {
                'make': make_name,
                'model': model_name,
                'version': 1,
                'formats': formats,
                'files': files,
            }
        updated_slugs.add(slug)

# Write back
with open(devices_path, 'w') as f:
    json.dump(manifest, f, indent=2)
    f.write('\n')

for slug in sorted(updated_slugs):
    dev = manifest['devices'][slug]
    print(f'  {slug}: {len(dev[\"files\"])} file(s), formats: {\", \".join(dev[\"formats\"])}')
"

# Show generated expected.json files for review
echo ""
echo "============================================"
echo "Review each expected.json and verify values."
echo "Remove the \"_generated\" flag once verified."
echo "============================================"
echo ""
find "${SCRIPT_DIR}/test_fixtures" -name "expected.json" -print | sort | while read -r f; do
    if python3 -c "import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get('_generated') else 1)" "$f" 2>/dev/null; then
        echo "  [NEW] $f"
    fi
done

# Show next steps
echo ""
echo "Next steps:"
echo "  1. Review and verify each expected.json above"
echo "     and record provenance: python3 scripts/provenance.py write FILE --help"
echo "  2. git add devices.json test_fixtures/ && git commit"
echo "  3. bash pack.sh <device-slug>   # to create a release"
