#!/usr/bin/env python3
"""Validate the extension index. Binary checks also require Android SDK Build-Tools."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import ipaddress
import json
import re
import socket
import time
import stat
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from apk_checks import IndexValidationError, require as _require, validate_arm64, verify_signed_apk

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
    r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?\Z"
)
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}\Z")
MANIFEST_KEYS = {
    "id", "name", "description", "version", "packageName", "serviceClass",
    "apiVersion", "capabilities", "runtime", "languages", "minAppVersion", "license", "sourceUrl", "author",
}


@dataclass(frozen=True)
class Entry:
    channel: str
    manifest: dict[str, Any]
    download_url: str
    sha256: str
    size_bytes: int
    verified_at: str
    signer_sha256: str
    verified_devices: tuple[str, ...]


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise IndexValidationError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def read_json(path: Path) -> Any:
    limit = 32 * 1024 if path.name == "index.json" else 512 * 1024
    _require(path.stat().st_size <= limit, f"{path.name} exceeds host size limit")
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_object_without_duplicate_keys)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise IndexValidationError(f"cannot read {path}: {error}") from error


def _https_url(value: Any, label: str, *, redirect: bool = False) -> str:
    _require(isinstance(value, str) and 0 < len(value) <= 2048, f"{label} must be a URL")
    _require(value.startswith("https://"), f"{label} must use HTTPS")
    _require(not any(c.isspace() or ord(c) < 32 or c in '\\#<>"' for c in value) and
             (redirect or "?" not in value) and not re.search(r"%(?![0-9a-fA-F]{2})", value),
             f"{label} is malformed")
    try:
        parsed = urllib.parse.urlsplit(value)
        host = parsed.hostname
        port = parsed.port
    except ValueError as error:
        raise IndexValidationError(f"{label} is malformed") from error
    _require(bool(host) and re.fullmatch(r"[A-Za-z0-9.-]+", host) is not None and
             all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", s) for s in host.rstrip(".").split("."))
             and port != 0 and not parsed.netloc.endswith(":"), f"{label} has invalid host or port")
    _require(parsed.username is None and parsed.password is None, f"{label} must not contain credentials")
    return value


def _semver(text: Any) -> bool:
    if not isinstance(text, str) or len(text) > 100 or not SEMVER_RE.fullmatch(text):
        return False
    preview = text.split("+", 1)[0].partition("-")[2]
    return not any(len(part) > 1 and part.startswith("0") and part.isdigit() for part in preview.split("."))


def _plain(text: Any, limit: int) -> bool:
    return (isinstance(text, str) and len(text.encode("utf-16-le")) <= limit * 2 and
            not any(ord(c) < 32 or 127 <= ord(c) < 160 for c in text))


def validate_manifest(value: Any, where: str) -> dict[str, Any]:
    _require(isinstance(value, dict), f"{where} must be an object")
    required = {"id", "name", "version", "apiVersion", "packageName", "serviceClass", "capabilities", "runtime"}
    _require(required <= value.keys(), f"{where} is missing fields: {', '.join(sorted(required - value.keys()))}")
    _require(value.keys() <= MANIFEST_KEYS, f"{where} has unknown fields: {', '.join(sorted(value.keys() - MANIFEST_KEYS))}")
    extension_id = value["id"]
    _require(isinstance(extension_id, str) and len(extension_id) <= 96 and not extension_id.startswith("builtin.")
             and ID_RE.fullmatch(extension_id) is not None, f"{where}.id is invalid")
    for key, limit in (("name", 128), ("description", 1024), ("author", 128), ("license", 128)):
        _require(_plain(value.get(key, ""), limit), f"{where}.{key} is invalid")
    _require(bool(value["name"].strip()), f"{where}.name is blank")
    _require(_semver(value["version"]), f"{where}.version must be SemVer")
    api_version = value["apiVersion"]
    _require(type(api_version) is int and 1 <= api_version <= MAX_API_VERSION, f"{where}.apiVersion is unsupported")
    if "minAppVersion" in value:
        _require(_semver(value["minAppVersion"]), f"{where}.minAppVersion must be SemVer")
    if "sourceUrl" in value:
        _https_url(value["sourceUrl"], f"{where}.sourceUrl")
    for key, pattern in (("packageName", PACKAGE_RE), ("serviceClass", SERVICE_RE)):
        _require(isinstance(value[key], str) and len(value[key]) <= 255 and pattern.fullmatch(value[key]) is not None,
                 f"{where}.{key} is invalid")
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
    _require(isinstance(languages, list) and len(languages) <= 256 and
             all(_plain(item, 64) and item.strip() for item in languages) and len(set(languages)) == len(languages),
             f"{where}.languages must contain non-blank strings")
    return value


def _normalized_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    return dict(manifest, capabilities=sorted(manifest["capabilities"]), runtime=sorted(manifest["runtime"]),
                description=manifest.get("description", ""), languages=manifest.get("languages", []))


def validate_entry(value: Any, expected_channel: str, where: str) -> Entry:
    _require(isinstance(value, dict), f"{where} must be an object")
    required = {"channel", "downloadUrl", "sha256", "sizeBytes", "manifest", "verifiedAt",
                "verifiedDevices", "signerSha256"}
    _require(set(value) == required, f"{where} has missing or unexpected fields")
    channel = value["channel"]
    _require(channel in CHANNELS and channel == expected_channel, f"{where}.channel does not match its channel file")
    url = _https_url(value["downloadUrl"], f"{where}.downloadUrl")
    digest = value["sha256"]
    _require(isinstance(digest, str) and SHA256_RE.fullmatch(digest) is not None, f"{where}.sha256 is invalid")
    size = value["sizeBytes"]
    _require(type(size) is int and 1 <= size <= MAX_PACKAGE_BYTES, f"{where}.sizeBytes is out of range")
    manifest = validate_manifest(value["manifest"], f"{where}.manifest")
    for key in ("sourceUrl", "author", "license", "minAppVersion"):
        _require(bool(manifest.get(key, "").strip()), f"{where}.manifest.{key} is required for distribution")
    _require(channel != "stable" or "-" not in manifest["version"].split("+")[0],
             f"{where} is a pre-release in the stable channel")
    verified_at = value["verifiedAt"]
    _require(isinstance(verified_at, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", verified_at),
             f"{where}.verifiedAt must use YYYY-MM-DD")
    try:
        date.fromisoformat(verified_at)
    except ValueError as error:
        raise IndexValidationError(f"{where}.verifiedAt is not a date") from error
    signer = value["signerSha256"]
    _require(isinstance(signer, str) and SHA256_RE.fullmatch(signer), f"{where}.signerSha256 is invalid")
    devices = value["verifiedDevices"]
    _require(isinstance(devices, list) and bool(devices) and all(d in ("android", "quest", "pico") for d in devices)
             and len(devices) == len(set(devices)), f"{where}.verifiedDevices is invalid")
    return Entry(channel, manifest, url, digest.lower(), size, verified_at, signer.lower(), tuple(devices))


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
    packages: set[str] = set()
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
            package = entry.manifest["packageName"]
            _require(package not in packages, f"duplicate Android package: {package}")
            packages.add(package)
            entries.append(entry)
    return entries


def validate_schemas(root: Path) -> None:
    """Resolve only the four local schemas. No schema can trigger a network fetch."""
    try:
        from jsonschema import Draft202012Validator, FormatChecker
        from referencing import Registry, Resource
    except ImportError as error:
        raise IndexValidationError("--schemas requires jsonschema (see README)") from error
    schemas = {}
    registry = Registry()
    for name in ("index", "channel", "index-entry", "manifest"):
        filename = f"extension-{name}.schema.json"
        schema = read_json(root / "schema" / filename)
        _require(schema.get("$id") == f"https://pocketosc.app/schema/{filename}", f"invalid $id for {name}")
        Draft202012Validator.check_schema(schema)
        registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
        schemas[name] = schema
    for name, path in [("index", root / "index.json")] + [
            ("channel", root / "channels" / f"{channel}.json") for channel in CHANNELS]:
        validator = Draft202012Validator(schemas[name], registry=registry, format_checker=FormatChecker())
        error = next(validator.iter_errors(read_json(path)), None)
        if error is not None:
            raise IndexValidationError(f"{path.name}{error.json_path}: {error.validator} failed")


def _safe_zip_name(name: str) -> bool:
    return (0 < len(name) <= 256 and all(32 <= ord(c) and not 127 <= ord(c) < 160 and c not in "\\:" for c in name)
            and all(part.strip() and part not in (".", "..") for part in name.removesuffix("/").split("/")))


def _check_zip_method(info: zipfile.ZipInfo) -> None:
    _require(info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) and (info.flag_bits & 1) == 0,
             "Android requires unencrypted stored or deflated ZIP entries")


def _validate_apk_container(apk_file: Any) -> None:
    with zipfile.ZipFile(apk_file) as apk:
        infos = apk.infolist()
        _require(1 <= len(infos) <= 32768, "invalid number of APK entries")
        seen: set[str] = set()
        has_manifest = False
        has_native = False
        has_arm64_native = False
        uncompressed_size = 0
        for info in infos:
            _check_zip_method(info)
            _require(_safe_zip_name(info.filename), f"unsafe APK path: {info.filename}")
            _require(info.filename not in seen, f"duplicate APK path: {info.filename}")
            seen.add(info.filename)
            mode = (info.external_attr >> 16) & 0o170000
            _require(mode != stat.S_IFLNK, f"APK contains a symbolic link: {info.filename}")
            _require(info.file_size <= MAX_APK_ENTRY_BYTES, f"APK entry is too large: {info.filename}")
            uncompressed_size += info.file_size
            if info.filename == "AndroidManifest.xml":
                has_manifest = info.file_size > 0
            if info.filename.startswith("lib/") and info.filename.endswith(".so"):
                _require(info.filename.count("/") == 2, "malformed native library path")
                has_native = True
                if info.filename.startswith("lib/arm64-v8a/"):
                    with apk.open(info) as lib:
                        validate_arm64(lib, info.file_size)
                    has_arm64_native = True
        _require(has_manifest, "extension.apk has no AndroidManifest.xml")
        _require(uncompressed_size <= MAX_APK_UNCOMPRESSED_BYTES, "extension.apk contents exceed the size limit")
        _require(not has_native or has_arm64_native, "extension.apk has native libraries but no arm64-v8a library")


def validate_package_archive(path: Path, expected: Entry, *, verify_apk: bool = True) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            _require(3 <= len(infos) <= 128, "extension package has too many ZIP entries")
            by_name: dict[str, zipfile.ZipInfo] = {}
            total_size = 0
            for info in infos:
                _check_zip_method(info)
                _require(_safe_zip_name(info.filename), f"unsafe package path: {info.filename}")
                _require(info.filename not in by_name, f"duplicate package path: {info.filename}")
                mode = (info.external_attr >> 16) & 0o170000
                _require(mode != stat.S_IFLNK, f"package contains a symbolic link: {info.filename}")
                by_name[info.filename] = info
                if info.is_dir():
                    _require(info.filename.startswith("licenses/") and info.file_size == 0, "unexpected directory")
                    continue
                if info.filename in ("checksums.json", "manifest.json"):
                    limit = 64 * 1024
                elif info.filename == "extension.apk":
                    limit = MAX_PACKAGE_ENTRY_BYTES
                else:
                    _require(info.filename == "icon.webp" or info.filename.startswith("licenses/"),
                             f"unexpected package file: {info.filename}")
                    limit = 1024 * 1024
                _require(0 < info.file_size <= limit, f"package entry outside size limit: {info.filename}")
                total_size += info.file_size
                _require(total_size <= MAX_PACKAGE_BYTES, "extension package contents exceed the size limit")
            required = {"manifest.json", "extension.apk", "checksums.json"}
            _require(required <= by_name.keys(), "extension package is missing required files")
            _require(not by_name["manifest.json"].is_dir() and not by_name["extension.apk"].is_dir() and
                     not by_name["checksums.json"].is_dir(), "required package files must be regular files")

            digests: dict[str, str] = {}
            manifest_bytes = b""
            checksums_bytes = b""
            apk_temp = tempfile.NamedTemporaryFile(suffix=".apk")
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
                    _require(count == info.file_size, f"incomplete package entry: {name}")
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
                if verify_apk:
                    verify_signed_apk(Path(apk_temp.name), packaged_manifest, expected.signer_sha256)
            finally:
                apk_temp.close()
    except (OSError, EOFError, zipfile.BadZipFile, zlib.error, RuntimeError, UnicodeError, json.JSONDecodeError) as error:
        raise IndexValidationError(f"invalid extension package {path.name}: {error}") from error


def _public_download(url: str, *, redirect: bool = False) -> None:
    parsed = urllib.parse.urlsplit(_https_url(url, "download", redirect=redirect))
    addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    _require(bool(addresses) and all(ipaddress.ip_address(a[4][0]).is_global for a in addresses),
             "index downloads must be publicly hosted")


class PublicRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public_download(newurl, redirect=True)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def verify_download(entry: Entry) -> None:
    _public_download(entry.download_url)
    opener = urllib.request.build_opener(PublicRedirects())
    request = urllib.request.Request(entry.download_url, headers={
        "User-Agent": "PocketOSC-extension-index-check", "Accept-Encoding": "identity",
    })
    digest = hashlib.sha256()
    size = 0
    with tempfile.NamedTemporaryFile(prefix="pocketosc-extension-", suffix=".pocketoscx") as temporary:
        with opener.open(request, timeout=30) as response:
            _require(response.status == 200, "download did not return a complete response")
            _require(response.headers.get("Content-Encoding", "identity").lower() == "identity",
                     "unexpected download encoding")
            content_length = response.headers.get("Content-Length")
            if content_length is not None:
                _require(content_length.lstrip("0") == str(entry.size_bytes),
                         f"download Content-Length does not match index: {entry.manifest['id']}")
            while chunk := response.read(64 * 1024):
                size += len(chunk)
                _require(size <= entry.size_bytes and size <= MAX_PACKAGE_BYTES,
                         f"download is larger than declared: {entry.manifest['id']}")
                digest.update(chunk)
                temporary.write(chunk)
            if content_length is not None and size < entry.size_bytes:
                # read(n) may return EOF without raising IncompleteRead on a dropped connection.
                raise ConnectionError("incomplete download")
        _require(size == entry.size_bytes, f"download size does not match index: {entry.manifest['id']}")
        _require(digest.hexdigest() == entry.sha256, f"download SHA-256 does not match index: {entry.manifest['id']}")
        temporary.flush()
        validate_package_archive(Path(temporary.name), entry)


def check_downloads(entries: list[Entry], attempts: int) -> list[str]:
    failed = []
    for entry in entries:
        if entry.channel == "archived":
            continue
        for attempt in range(1, attempts + 1):
            try:
                verify_download(entry)
                break
            except IndexValidationError as error:
                print(f"{entry.manifest['id']}: {error}", file=sys.stderr)
                failed.append(entry.manifest["id"])
                break
            except (OSError, http.client.HTTPException) as error:
                print(f"{entry.manifest['id']}: {type(error).__name__} ({attempt}/{attempts})", file=sys.stderr)
                if attempt == attempts:
                    failed.append(entry.manifest["id"])
                else:
                    time.sleep(2 ** attempt)
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1],
                        help="index repository root (default: parent of scripts/)")
    parser.add_argument("--schemas", action="store_true", help="check Draft 2020-12 schemas and local references")
    parser.add_argument("--verify-downloads", action="store_true",
                        help="verify active downloads and signed APKs with the Android SDK")
    parser.add_argument("--attempts", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--report", type=Path, help="write IDs requiring manual review")
    args = parser.parse_args(argv)
    try:
        entries = load_index(args.root)
        if args.schemas:
            validate_schemas(args.root)
        if args.verify_downloads:
            failed = check_downloads(entries, args.attempts)
            if args.report:
                args.report.write_text(json.dumps({"reviewRequired": failed}, indent=2) + "\n", encoding="utf-8")
            if failed:
                raise IndexValidationError("review required for: " + ", ".join(failed))
        print(f"Index valid: {len(entries)} entries across {len(CHANNELS)} channels")
        if args.verify_downloads:
            count = sum(entry.channel != "archived" for entry in entries)
            print(f"Verified {count} active downloads and signed APKs")
        return 0
    except (IndexValidationError, OSError, urllib.error.URLError) as error:
        print(f"Index validation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
