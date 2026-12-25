#!/usr/bin/env python3
"""Write and enforce sample provenance.

    provenance.py write FILE --author A --license SPDX --license-url URL --source-url URL
                  [--source-sha256 H] [--retrieved-at T] [--modifications TEXT]
    provenance.py check SLUG      # everything pack.sh requires before it publishes a device
    provenance.py record SLUG VERSION TARBALL    # store the published tarball's hash
"""

import argparse
import datetime
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEVICES = ROOT / "devices.json"
WITHDRAWN = ROOT / "withdrawn.json"
MAX_BYTES = 100 * 1024 * 1024
LICENSES = {"CC0-1.0", "CC-BY-4.0"}
REQUIRED = ("source_url", "author", "license", "license_url", "retrieved_at", "sha256", "size")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load(path):
    return json.loads(path.read_text())


def dump(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def locate(name):
    hits = [p for p in (ROOT / "test_data").rglob(name) if p.is_file()]
    if len(hits) != 1:
        sys.exit(f"ERROR: expected one {name} under test_data/, found {len(hits)}")
    return hits[0]


def sidecar(image):
    return ROOT / "test_fixtures" / image.relative_to(ROOT / "test_data").with_suffix("") / "provenance.json"


def parse_time(text):
    """An ISO 8601 timestamp with an explicit offset."""
    when = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise ValueError("no UTC offset")
    return when


def write(args):
    image = locate(args.file)
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = {
        "source_url": args.source_url,
        "author": args.author,
        "license": args.license,
        "license_url": args.license_url,
        "retrieved_at": args.retrieved_at or now,
        "sha256": sha256(image),
        "size": image.stat().st_size,
    }
    if args.source_sha256:
        record["source_sha256"] = args.source_sha256
    if args.modifications:
        record["modifications"] = args.modifications
    dump(sidecar(image), record)


def gps_tags(image):
    out = subprocess.run(["exiftool", "-j", "-a", "-G1", "-GPS*", str(image)],
                         capture_output=True, text=True, check=True).stdout
    return [k for k in json.loads(out)[0] if k != "SourceFile"]


def check(args):
    device = load(DEVICES)["devices"].get(args.slug)
    if device is None:
        sys.exit(f"ERROR: {args.slug} is not in devices.json")
    withdrawn = {entry["sha256"] for entry in load(WITHDRAWN)["files"]}
    folder = ROOT / "test_data" / device["make"] / device["model"]
    images = sorted(p for p in folder.iterdir() if p.is_file()) if folder.is_dir() else []
    errors = []
    if [p.name for p in images] != sorted(device["files"]):
        errors.append(f"{folder} does not hold exactly the files devices.json lists")
    for image in images:
        path = sidecar(image)
        if not path.exists():
            errors.append(f"{image.name}: no provenance.json")
            continue
        record = load(path)
        errors += [f"{image.name}: provenance lacks {k}" for k in REQUIRED if not record.get(k)]
        if record.get("license") not in LICENSES:
            errors.append(f"{image.name}: licence {record.get('license')!r} is not one of {sorted(LICENSES)}")
        try:
            parse_time(record.get("retrieved_at", ""))
        except ValueError as e:
            errors.append(f"{image.name}: retrieved_at is not ISO 8601 with an offset ({e})")
        digest = sha256(image)
        if digest != record.get("sha256"):
            errors.append(f"{image.name}: contents do not match provenance sha256")
        if digest in withdrawn or record.get("source_sha256") in withdrawn:
            errors.append(f"{image.name}: withdrawn, see withdrawn.json")
        if image.stat().st_size > MAX_BYTES:
            errors.append(f"{image.name}: larger than {MAX_BYTES} bytes")
        if tags := gps_tags(image):
            errors.append(f"{image.name}: carries location tags {tags}")
        expected = path.with_name("expected.json")
        if not expected.exists() or load(expected).get("_generated"):
            errors.append(f"{image.name}: expected.json is missing or not reviewed")
    if errors:
        sys.exit("ERROR: not publishable\n  " + "\n  ".join(errors))
    print(f"  Provenance: {len(images)} image(s) checked")


def record(args):
    manifest = load(DEVICES)
    device = manifest["devices"][args.slug]
    releases = device.setdefault("releases", {})
    if args.version in releases:
        sys.exit(f"ERROR: {args.slug} v{args.version} is already recorded; publish a new version")
    for entry in releases.values():
        if entry["status"] == "active":
            entry["status"] = "superseded"
    tarball = Path(args.tarball)
    releases[args.version] = {"status": "active", "sha256": sha256(tarball),
                              "size": tarball.stat().st_size, "files": device["files"]}
    device["version"] = int(args.version)
    dump(DEVICES, manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    p = commands.add_parser("write")
    p.add_argument("file")
    for flag in ("author", "license", "license-url", "source-url"):
        p.add_argument(f"--{flag}", required=True)
    for flag in ("source-sha256", "retrieved-at", "modifications"):
        p.add_argument(f"--{flag}")
    p.set_defaults(run=write)
    p = commands.add_parser("check")
    p.add_argument("slug")
    p.set_defaults(run=check)
    p = commands.add_parser("record")
    for name in ("slug", "version", "tarball"):
        p.add_argument(name)
    p.set_defaults(run=record)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
