#!/usr/bin/env python3
"""Print a validated index record for a local UTF-8 .pocketoscx file."""
import argparse
import hashlib
import json
from datetime import date
from pathlib import Path

from validate_index import CHANNELS, MAX_PACKAGE_BYTES, IndexValidationError, parse_data, validate_entry, validate_package


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--url", required=True, help="HTTPS URL of the same immutable file")
    parser.add_argument("--channel", required=True, choices=CHANNELS)
    parser.add_argument("--verified", required=True, type=date.fromisoformat)
    parser.add_argument("--device", choices=["android", "quest", "pico"], action="append", required=True)
    args = parser.parse_args()
    try:
        with args.package.open("rb") as source:
            data = source.read(MAX_PACKAGE_BYTES + 1)
        package = parse_data(data, "package")
        if not isinstance(package, dict):
            raise IndexValidationError("package must be an object")
        raw = dict(channel=args.channel, downloadUrl=args.url, sizeBytes=len(data),
                   sha256=hashlib.sha256(data).hexdigest(), verifiedAt=args.verified.isoformat(),
                   verifiedDevices=args.device, manifest=package.get("manifest"))
        entry = validate_entry(raw, args.channel, args.package.name)
        validate_package(data, entry)
    except (IndexValidationError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(raw, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
