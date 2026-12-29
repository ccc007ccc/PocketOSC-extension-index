#!/usr/bin/env python3
"""Validate a PocketOSC extension index using only Python's standard library."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Any

CHANNELS = ("stable", "experimental", "archived")
MAX_API_VERSION = 1
MAX_PACKAGE_BYTES = 128 * 1024 * 1024
MAX_PACKAGE_ENTRY_BYTES = 120 * 1024 * 1024
MAX_APK_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
MAX_APK_ENTRY_BYTES = 600 * 1024 * 1024
ID_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*\Z")
PACKAGE_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+\Z")
SERVICE_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+\Z")
SEMVER_RE = re.compile(
    r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?\Z"
)
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}\Z")
MANIFEST_KEYS = {
    "id", "name", "description", "version", "packageName", "serviceClass",
    "apiVersion", "capabilities", "runtime", "languages", "minAppVersion", "license", "sourceUrl",
}


class IndexValidationError(ValueError):
    pass


@dataclass(frozen=True)
class Entry:
    channel: str
    manifest: dict[str, Any]
    download_url: str
    sha256: str
    size_bytes: int
    verified_at: str


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise IndexValidationError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_object_without_duplicate_keys)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise IndexValidationError(f"cannot read {path}: {error}") from error


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise IndexValidationError(message)


def _https_url(value: Any, label: str) -> str:
    _require(isinstance(value, str) and bool(value), f"{label} must be a URL")
    try:
        parsed = urllib.parse.urlsplit(value)
    except ValueError as error:
        raise IndexValidationError(f"{label} is malformed") from error
    _require(parsed.scheme.lower() == "https" and bool(parsed.hostname), f"{label} must use HTTPS")
    _require(parsed.username is None and parsed.password is None, f"{label} must not contain credentials")
    return value


def _default_package_name(extension_id: str) -> str:
    parts = []
    for segment in extension_id.split("."):
        normalized = segment.replace("-", "_")
        if normalized[:1].isdigit():
            normalized = "x_" + normalized
        parts.append(normalized)
    return ".".join(parts)


def validate_manifest(value: Any, where: str) -> dict[str, Any]:
    _require(isinstance(value, dict), f"{where} must be an object")
    required = {"id", "name", "version", "apiVersion", "capabilities", "runtime"}
    _require(required <= value.keys(), f"{where} is missing fields: {', '.join(sorted(required - value.keys()))}")
    _require(value.keys() <= MANIFEST_KEYS, f"{where} has unknown fields: {', '.join(sorted(value.keys() - MANIFEST_KEYS))}")
    extension_id = value["id"]
    _require(isinstance(extension_id, str) and ID_RE.fullmatch(extension_id) is not None, f"{where}.id is invalid")
    _require(isinstance(value["name"], str) and bool(value["name"].strip()), f"{where}.name is blank")
    _require(isinstance(value["version"], str) and SEMVER_RE.fullmatch(value["version"]) is not None,
             f"{where}.version must be SemVer")
    api_version = value["apiVersion"]
    _require(type(api_version) is int and 1 <= api_version <= MAX_API_VERSION,
             f"{where}.apiVersion is unsupported")
    for key in ("description", "minAppVersion", "license", "sourceUrl"):
        if key in value:
            _require(isinstance(value[key], str), f"{where}.{key} must be a string")
    if value.get("minAppVersion"):
        _require(SEMVER_RE.fullmatch(value["minAppVersion"]) is not None,
                 f"{where}.minAppVersion must be SemVer")
    if value.get("sourceUrl"):
        _https_url(value["sourceUrl"], f"{where}.sourceUrl")
    package_name = value.get("packageName", _default_package_name(extension_id))
    _require(isinstance(package_name, str) and PACKAGE_RE.fullmatch(package_name) is not None,
             f"{where}.packageName is invalid")
    service_class = value.get("serviceClass", "")
    _require(isinstance(service_class, str) and
             (not service_class or SERVICE_RE.fullmatch(service_class) is not None),
             f"{where}.serviceClass is invalid")
    capabilities = value["capabilities"]
    allowed_capabilities = {"speech_recognition", "translation"}
    _require(isinstance(capabilities, list) and bool(capabilities), f"{where}.capabilities must be a non-empty array")
    _require(all(isinstance(item, str) and item in allowed_capabilities for item in capabilities),
             f"{where}.capabilities contains an unsupported value")
    _require(len(set(capabilities)) == len(capabilities), f"{where}.capabilities contains duplicates")
    runtimes = value["runtime"]
    allowed_runtimes = {"cloud", "offline", "lan"}
    _require(isinstance(runtimes, list) and bool(runtimes), f"{where}.runtime must be a non-empty array")
    _require(all(isinstance(item, str) and item in allowed_runtimes for item in runtimes),
             f"{where}.runtime contains an unsupported value")
    _require(len(set(runtimes)) == len(runtimes), f"{where}.runtime contains duplicates")
    languages = value.get("languages", [])
    _require(isinstance(languages, list) and all(isinstance(item, str) and item.strip() for item in languages),
             f"{where}.languages must contain non-blank strings")
    return value


def _normalized_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    extension_id = manifest["id"]
    return {
        "id": extension_id,
        "name": manifest["name"],
        "description": manifest.get("description", ""),
        "version": manifest["version"],
        "packageName": manifest.get("packageName", _default_package_name(extension_id)),
        "serviceClass": manifest.get("serviceClass", ""),
        "apiVersion": manifest["apiVersion"],
        "capabilities": sorted(manifest["capabilities"]),
        "runtime": sorted(manifest["runtime"]),
        "languages": manifest.get("languages", []),
        "minAppVersion": manifest.get("minAppVersion", ""),
        "license": manifest.get("license", ""),
        "sourceUrl": manifest.get("sourceUrl", ""),
    }


def _validate_verified_at(value: Any, where: str) -> str:
    if value == "":
        return ""
    _require(isinstance(value, str), f"{where}.verifiedAt must be a string")
    try:
        if "T" in value:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            date.fromisoformat(value)
    except ValueError as error:
        raise IndexValidationError(f"{where}.verifiedAt must be ISO 8601") from error
    return value


def validate_entry(value: Any, expected_channel: str, where: str) -> Entry:
    _require(isinstance(value, dict), f"{where} must be an object")
    required = {"channel", "downloadUrl", "sha256", "sizeBytes", "manifest"}
    allowed = required | {"verifiedAt"}
    _require(required <= value.keys(), f"{where} is missing required fields")
    _require(value.keys() <= allowed, f"{where} has unknown fields")
    channel = value["channel"]
    _require(channel == expected_channel, f"{where}.channel does not match its channel file")
    url = _https_url(value["downloadUrl"], f"{where}.downloadUrl")
    digest = value["sha256"]
    _require(isinstance(digest, str) and SHA256_RE.fullmatch(digest) is not None, f"{where}.sha256 is invalid")
    size = value["sizeBytes"]
    _require(type(size) is int and 1 <= size <= MAX_PACKAGE_BYTES, f"{where}.sizeBytes is out of range")
    manifest = validate_manifest(value["manifest"], f"{where}.manifest")
    verified_at = _validate_verified_at(value.get("verifiedAt", ""), where)
    return Entry(channel, manifest, url, digest.lower(), size, verified_at)


def load_index(root: Path) -> list[Entry]:
    index = read_json(root / "index.json")
    _require(isinstance(index, dict) and set(index) == {"schemaVersion", "channels"},
             "index.json must contain only schemaVersion and channels")
    _require(type(index["schemaVersion"]) is int and index["schemaVersion"] == 1,
             "index.json has an unsupported schemaVersion")
    channels = index["channels"]
    _require(isinstance(channels, dict) and set(channels) == set(CHANNELS),
             "index.json must reference all three channels")

    extension_ids: set[str] = set()
    entries: list[Entry] = []
    for channel in CHANNELS:
        expected_path = f"channels/{channel}.json"
        _require(channels[channel] == expected_path, f"index.json has an invalid {channel} path")
        channel_doc = read_json(root / expected_path)
        _require(isinstance(channel_doc, dict) and set(channel_doc) == {"schemaVersion", "channel", "entries"},
                 f"{expected_path} has unexpected fields")
        _require(type(channel_doc["schemaVersion"]) is int and channel_doc["schemaVersion"] == 1,
                 f"{expected_path} has an unsupported schemaVersion")
        _require(channel_doc["channel"] == channel, f"{expected_path} declares the wrong channel")
        _require(isinstance(channel_doc["entries"], list), f"{expected_path}.entries must be an array")
        for index, raw_entry in enumerate(channel_doc["entries"]):
            entry = validate_entry(raw_entry, channel, f"{expected_path}.entries[{index}]")
            extension_id = entry.manifest["id"]
            _require(extension_id not in extension_ids, f"duplicate extension id across channels: {extension_id}")
            extension_ids.add(extension_id)
            entries.append(entry)
    return entries


def _safe_zip_name(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name:
        return False
    path = PurePosixPath(name.rstrip("/"))
    return bool(path.parts) and all(part not in ("", ".", "..") for part in path.parts)


def _read_zip_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    _require(info.file_size <= limit, f"package entry is too large: {info.filename}")
    with archive.open(info) as source:
        data = source.read(limit + 1)
    _require(len(data) <= limit, f"package entry is too large: {info.filename}")
    return data


def _validate_apk_container(apk_file: Any) -> None:
    with zipfile.ZipFile(apk_file) as apk:
        infos = apk.infolist()
        seen: set[str] = set()
        has_manifest = False
        has_native = False
        has_arm64_native = False
        uncompressed_size = 0
        for info in infos:
            _require(_safe_zip_name(info.filename), f"unsafe APK path: {info.filename}")
            _require(info.filename not in seen, f"duplicate APK path: {info.filename}")
            seen.add(info.filename)
            mode = (info.external_attr >> 16) & 0o170000
            _require(mode != stat.S_IFLNK, f"APK contains a symbolic link: {info.filename}")
            _require(info.file_size <= MAX_APK_ENTRY_BYTES, f"APK entry is too large: {info.filename}")
            uncompressed_size += info.file_size
            if info.filename == "AndroidManifest.xml":
                has_manifest = True
            if info.filename.startswith("lib/") and info.filename.endswith(".so"):
                has_native = True
                if info.filename.startswith("lib/arm64-v8a/"):
                    has_arm64_native = True
        _require(has_manifest, "extension.apk has no AndroidManifest.xml")
        _require(uncompressed_size <= MAX_APK_UNCOMPRESSED_BYTES, "extension.apk contents exceed the size limit")
        _require(not has_native or has_arm64_native, "extension.apk has native libraries but no arm64-v8a library")


def validate_package_archive(path: Path, expected: Entry) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            _require(len(infos) <= 4096, "extension package has too many ZIP entries")
            by_name: dict[str, zipfile.ZipInfo] = {}
            total_size = 0
            for info in infos:
                _require(_safe_zip_name(info.filename), f"unsafe package path: {info.filename}")
                _require(info.filename not in by_name, f"duplicate package path: {info.filename}")
                mode = (info.external_attr >> 16) & 0o170000
                _require(mode != stat.S_IFLNK, f"package contains a symbolic link: {info.filename}")
                by_name[info.filename] = info
                if info.is_dir():
                    continue
                _require(info.file_size <= MAX_PACKAGE_ENTRY_BYTES, f"package entry is too large: {info.filename}")
                total_size += info.file_size
                _require(total_size <= MAX_PACKAGE_BYTES, "extension package contents exceed the size limit")
            required = {"manifest.json", "extension.apk", "checksums.json"}
            _require(required <= by_name.keys(), "extension package is missing required files")
            _require(not by_name["manifest.json"].is_dir() and not by_name["extension.apk"].is_dir() and
                     not by_name["checksums.json"].is_dir(), "required package files must be regular files")

            digests: dict[str, str] = {}
            manifest_bytes = b""
            checksums_bytes = b""
            apk_temp = tempfile.TemporaryFile()
            try:
                for name, info in by_name.items():
                    if info.is_dir():
                        continue
                    digest = hashlib.sha256()
                    count = 0
                    saved = bytearray() if name in {"manifest.json", "checksums.json"} else None
                    with archive.open(info) as source:
                        while chunk := source.read(64 * 1024):
                            count += len(chunk)
                            _require(count <= MAX_PACKAGE_ENTRY_BYTES, f"package entry is too large: {name}")
                            digest.update(chunk)
                            if saved is not None:
                                saved.extend(chunk)
                            if name == "extension.apk":
                                apk_temp.write(chunk)
                    digests[name] = digest.hexdigest()
                    if name == "manifest.json":
                        manifest_bytes = bytes(saved or b"")
                    elif name == "checksums.json":
                        checksums_bytes = bytes(saved or b"")
                manifest_doc = json.loads(manifest_bytes.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys)
                packaged_manifest = validate_manifest(manifest_doc, "package manifest")
                _require(_normalized_manifest(packaged_manifest) == _normalized_manifest(expected.manifest),
                         "package manifest does not match the index entry")
                checksums = json.loads(checksums_bytes.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys)
                _require(isinstance(checksums, dict), "checksums.json must be an object")
                expected_names = set(digests) - {"checksums.json"}
                _require(set(checksums) == expected_names, "checksums.json does not cover exactly the package files")
                for name in expected_names:
                    checksum = checksums[name]
                    _require(isinstance(checksum, str) and SHA256_RE.fullmatch(checksum) is not None and
                             checksum.lower() == digests[name], f"package checksum mismatch: {name}")
                _require(by_name["extension.apk"].file_size > 0, "extension.apk is empty")
                apk_temp.seek(0)
                _validate_apk_container(apk_temp)
            finally:
                apk_temp.close()
    except (OSError, zipfile.BadZipFile, RuntimeError, UnicodeError, json.JSONDecodeError) as error:
        raise IndexValidationError(f"invalid extension package {path.name}: {error}") from error


def verify_download(entry: Entry) -> None:
    request = urllib.request.Request(entry.download_url, headers={"User-Agent": "PocketOSC-extension-index-check"})
    digest = hashlib.sha256()
    size = 0
    with tempfile.NamedTemporaryFile(prefix="pocketosc-extension-", suffix=".pocketoscx") as temporary:
        with urllib.request.urlopen(request, timeout=30) as response:
            final_url = response.geturl()
            _https_url(final_url, "download redirect")
            content_length = response.headers.get("Content-Length")
            if content_length is not None:
                _require(content_length.isdigit() and int(content_length) == entry.size_bytes,
                         f"download Content-Length does not match index: {entry.manifest['id']}")
            while chunk := response.read(64 * 1024):
                size += len(chunk)
                _require(size <= entry.size_bytes and size <= MAX_PACKAGE_BYTES,
                         f"download is larger than declared: {entry.manifest['id']}")
                digest.update(chunk)
                temporary.write(chunk)
        _require(size == entry.size_bytes, f"download size does not match index: {entry.manifest['id']}")
        _require(digest.hexdigest() == entry.sha256, f"download SHA-256 does not match index: {entry.manifest['id']}")
        temporary.flush()
        validate_package_archive(Path(temporary.name), entry)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1],
                        help="index repository root (default: parent of scripts/)")
    parser.add_argument("--verify-downloads", action="store_true",
                        help="download every entry and verify package size, hash, and ZIP contents")
    args = parser.parse_args(argv)
    try:
        entries = load_index(args.root)
        if args.verify_downloads:
            for entry in entries:
                verify_download(entry)
        print(f"Index valid: {len(entries)} entries across {len(CHANNELS)} channels")
        if args.verify_downloads:
            print("All indexed downloads passed size, SHA-256, and package checks")
        return 0
    except (IndexValidationError, OSError, urllib.error.URLError) as error:
        print(f"Index validation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
