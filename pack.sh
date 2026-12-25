#!/usr/bin/env bash
# Pack and release per-device test fixture tarballs.
#
# Usage:
#   bash pack.sh <device-slug>                    # pack one device, auto-version
#   bash pack.sh <device-slug> --version <N>      # pack with explicit version
#   bash pack.sh --all                            # pack all devices
#   bash pack.sh <device-slug> --dry-run          # preview without uploading
#
# Prerequisites:
#   - GNU tar, exiftool, and gh authenticated to GitHub (gh not needed for --dry-run)
#   - test_data/ and test_fixtures/ populated (run ingest.sh first)
#   - devices.json up to date
#
# Each device (Make/Model) gets its own GitHub Release and tarball so the
# main rawshift repo can fetch only the devices it needs.
#
# Examples:
#   bash pack.sh sony-ilce-6700 --dry-run         # preview contents
#   bash pack.sh sony-ilce-6700                   # pack and release
#   bash pack.sh --all --dry-run                  # preview all devices

set -euo pipefail

REPO="visualcommons/rawshift-test-fixtures"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEVICES_JSON="${SCRIPT_DIR}/devices.json"
TEST_DATA="${SCRIPT_DIR}/test_data"
TEST_FIXTURES="${SCRIPT_DIR}/test_fixtures"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

DRY_RUN=false

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
require_python() {
    if ! command -v python3 &>/dev/null; then
        echo "ERROR: python3 is required" >&2
        exit 1
    fi
}

require_gh() {
    if ! command -v gh &>/dev/null; then
        echo "ERROR: gh CLI is required for releasing" >&2
        exit 1
    fi
}

# Read a field from devices.json for a given slug
device_field() {
    local slug="$1" field="$2"
    python3 -c "
import json, sys
d = json.load(open('${DEVICES_JSON}'))
dev = d['devices'].get('${slug}')
if not dev:
    print(f'ERROR: device \"${slug}\" not found in devices.json', file=sys.stderr)
    sys.exit(1)
print(dev['${field}'])
"
}

# Get all device slugs from devices.json
all_slugs() {
    python3 -c "
import json
d = json.load(open('${DEVICES_JSON}'))
for slug in sorted(d['devices']):
    print(slug)
"
}

# Human-readable file size
human_size() {
    local bytes="$1"
    if (( bytes >= 1048576 )); then
        echo "$(( bytes / 1048576 ))M"
    elif (( bytes >= 1024 )); then
        echo "$(( bytes / 1024 ))K"
    else
        echo "${bytes}B"
    fi
}

# ---------------------------------------------------------------------------
# Pack a single device
# ---------------------------------------------------------------------------
pack_device() {
    local slug="$1"
    local version="$2"
    local make model tag tarball staging

    make="$(device_field "${slug}" "make")"
    model="$(device_field "${slug}" "model")"
    tag="device/${slug}/v${version}"
    tarball="rawshift-fixtures-${slug}-v${version}.tar.gz"
    staging="${TMP_DIR}/${slug}"

    echo "=== ${slug} (${make}/${model}) v${version} ==="
    echo "  Release tag:  ${tag}"
    echo "  Tarball:      ${tarball}"
    echo ""

    mkdir -p "${staging}/test_data/${make}/${model}" "${staging}/test_fixtures/${make}/${model}"

    # Copy test data (binary image files)
    local data_src="${TEST_DATA}/${make}/${model}"
    python3 "${SCRIPT_DIR}/scripts/provenance.py" check "${slug}"

    local file_count=0
    local total_bytes=0
    echo "  Files to include:"
    for f in "${data_src}"/*; do
        [[ -f "$f" ]] || continue
        local name fsize
        name="$(basename "$f")"
        fsize="$(stat --format='%s' "$f" 2>/dev/null || stat -f '%z' "$f" 2>/dev/null)"
        echo "    test_data/${make}/${model}/${name}  ($(human_size "${fsize}"))"
        cp "$f" "${staging}/test_data/${make}/${model}/${name}"
        file_count=$((file_count + 1))
        total_bytes=$((total_bytes + fsize))
    done

    # Copy test fixtures (sidecar metadata directories)
    local fixtures_src="${TEST_FIXTURES}/${make}/${model}"
    local sidecar_count=0
    if [[ -d "${fixtures_src}" ]]; then
        cp -r "${fixtures_src}/." "${staging}/test_fixtures/${make}/${model}/"
        echo ""
        echo "  Sidecars:"
        while IFS= read -r -d '' sf; do
            local rel="${sf#"${fixtures_src}/"}"
            echo "    test_fixtures/${make}/${model}/${rel}"
            sidecar_count=$((sidecar_count + 1))
        done < <(find "${fixtures_src}" -type f -print0 | sort -z)
    else
        echo "  WARNING: no fixture dir at ${fixtures_src}"
    fi

    # Create tarball
    echo ""
    # Reproducible: the same inputs always give the same sha256.
    tar --sort=name --mtime='2000-01-01 00:00Z' --owner=0 --group=0 --numeric-owner \
        -cf - -C "${staging}" test_data test_fixtures | gzip -n > "${TMP_DIR}/${tarball}"
    local tarball_size
    tarball_size="$(stat --format='%s' "${TMP_DIR}/${tarball}" 2>/dev/null || stat -f '%z' "${TMP_DIR}/${tarball}" 2>/dev/null)"

    echo "  Summary: ${file_count} image(s) ($(human_size "${total_bytes}")), ${sidecar_count} sidecar(s)"
    echo "  Tarball size: $(human_size "${tarball_size}")"

    if [[ "${DRY_RUN}" == "true" ]]; then
        echo ""
        echo "  [DRY RUN] Would create release '${tag}' and upload ${tarball}"
        echo "  [DRY RUN] Tarball saved to: ${TMP_DIR}/${tarball}"
        echo ""
        # List tarball contents
        echo "  Tarball contents:"
        tar -tzf "${TMP_DIR}/${tarball}" | sed 's/^/    /'
        echo ""
        return
    fi

    # Published versions are immutable: never upload into an existing release.
    if gh release view "${tag}" --repo "${REPO}" &>/dev/null; then
        echo "ERROR: ${tag} is already published; publish a new version instead" >&2
        exit 1
    fi
    echo "  Creating release ${tag}..."
    gh release create "${tag}" "${TMP_DIR}/${tarball}" \
        --repo "${REPO}" \
        --title "${slug} v${version}" \
        --notes "Test fixtures for ${make} ${model} (v${version}). Source, author and licence of each image: provenance.json."

    python3 "${SCRIPT_DIR}/scripts/provenance.py" record "${slug}" "${version}" "${TMP_DIR}/${tarball}"
    echo "  Updated devices.json: ${slug} → v${version}"
    echo "  Done: ${tarball}"
    echo ""
}

# ---------------------------------------------------------------------------
# Parse arguments
# ---------------------------------------------------------------------------
require_python

if [[ $# -eq 0 ]]; then
    echo "Usage:"
    echo "  bash pack.sh <device-slug>                # pack one device"
    echo "  bash pack.sh <device-slug> --version <N>  # explicit version"
    echo "  bash pack.sh <device-slug> --dry-run      # preview without uploading"
    echo "  bash pack.sh --all                        # pack all devices"
    echo "  bash pack.sh --all --dry-run              # preview all devices"
    echo ""
    echo "Available devices (from devices.json):"
    all_slugs | while read -r s; do
        local_ver="$(device_field "$s" "version" 2>/dev/null || echo "?")"
        echo "  ${s} (current: v${local_ver})"
    done
    exit 1
fi

PACK_ALL=false
TARGET_SLUGS=()
EXPLICIT_VERSION=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --all)
            PACK_ALL=true
            shift
            ;;
        --version)
            EXPLICIT_VERSION="$2"
            shift 2
            ;;
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        -*)
            echo "Unknown option: $1" >&2
            exit 1
            ;;
        *)
            TARGET_SLUGS+=("$1")
            shift
            ;;
    esac
done

# gh is only required for actual uploads
if [[ "${DRY_RUN}" != "true" ]]; then
    require_gh
fi

# ---------------------------------------------------------------------------
# Determine targets
# ---------------------------------------------------------------------------
if [[ "${PACK_ALL}" == "true" ]]; then
    mapfile -t TARGET_SLUGS < <(all_slugs)
fi

if [[ ${#TARGET_SLUGS[@]} -eq 0 ]]; then
    echo "ERROR: no devices specified" >&2
    exit 1
fi

# ---------------------------------------------------------------------------
# Pack each device
# ---------------------------------------------------------------------------
if [[ "${DRY_RUN}" == "true" ]]; then
    echo "[DRY RUN] Previewing — nothing will be uploaded"
    echo ""
fi

echo "Packing devices: ${TARGET_SLUGS[*]}"
echo ""

for slug in "${TARGET_SLUGS[@]}"; do
    if [[ -n "${EXPLICIT_VERSION}" ]]; then
        version="${EXPLICIT_VERSION}"
    else
        # Use the version from devices.json
        version="$(device_field "${slug}" "version")"

        # If not dry-run and this version's release already exists, auto-increment
        if [[ "${DRY_RUN}" != "true" ]]; then
            current_tag="device/${slug}/v${version}"
            if gh release view "${current_tag}" --repo "${REPO}" &>/dev/null; then
                version=$(( version + 1 ))
            fi
        fi
    fi
    pack_device "${slug}" "${version}"
done

if [[ "${DRY_RUN}" == "true" ]]; then
    echo "Done (dry run). Run without --dry-run to create releases."
else
    echo "All done. Commit devices.json: it records each published hash."
fi
