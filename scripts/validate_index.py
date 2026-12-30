#!/usr/bin/env python3
"""Validate the PocketOSC catalog and its data-only extension packages."""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import http.client
import ipaddress
import json
import re
import socket
import time
import sys
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any


class IndexValidationError(ValueError):
    """A bad record needs manual review, not a delivery retry."""


def _require(condition: Any, message: str) -> None:
    if not condition:
        raise IndexValidationError(message)


CHANNELS = ("stable", "experimental", "archived")
MAX_API_VERSION = 1
MAX_PACKAGE_BYTES = 512 * 1024
GRAPH_DIGEST = "5dc5bbfcc0abc484dd0d435b0b758490723422ce39b9238de0e145e7bdf87e04"
MODELS = {
    "vosk": {"zh-CN": "vosk-model-small-cn-0.22", "en-US": "vosk-model-small-en-us-0.15"},
    "wetype-ctc": {"zh-CN": "wetype-20260710"},
}
TARGETS = {"zh": ("ZH-HANS", "ZH-HANT"), "en": ("EN-US", "EN-GB"), "ja": ("JA",), "ko": ("KO",)}
ID_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*\Z")
SEMVER_RE = re.compile(
    r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?\Z"
)
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}\Z")
MANIFEST_KEYS = {
    "id", "name", "description", "version", "engine",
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
    verified_devices: tuple[str, ...]


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise IndexValidationError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def parse_data(data: bytes, where: str) -> Any:
    def unsupported(_: Any) -> None:
        raise IndexValidationError(f"{where} contains an invalid number")

    remaining = 80_000

    def check(value: Any, depth: int) -> None:
        nonlocal remaining
        remaining -= 1
        _require(remaining >= 0 and depth <= 24 and value is not None, f"{where} contains unsupported data")
        if isinstance(value, dict):
            for key, child in value.items():
                _require(len(key.encode()) <= 256 * 1024, f"{where} has an oversized key")
                check(child, depth + 1)
        elif isinstance(value, list):
            for child in value:
                check(child, depth + 1)
        elif isinstance(value, str):
            _require(len(value.encode()) <= 256 * 1024, f"{where} has an oversized value")

    try:
        parsed = json.loads(data.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys,
                            parse_constant=unsupported, parse_float=unsupported)
        check(parsed, 0)
        return parsed
    except IndexValidationError:
        raise
    except (ValueError, RecursionError, UnicodeError) as error:
        raise IndexValidationError(f"{where} is not valid UTF-8 JSON") from error


def read_json(path: Path) -> Any:
    limit = 32 * 1024 if path.name == "index.json" else 512 * 1024
    _require(path.stat().st_size <= limit, f"{path.name} exceeds host size limit")
    return parse_data(path.read_bytes(), path.name)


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
    required = MANIFEST_KEYS - {"description"}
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
    for key in ("license", "author"):
        _require(value[key].strip(), f"{where}.{key} must not be blank")
    engine = value["engine"]
    _require(isinstance(engine, str) and engine in (*MODELS, "deepl", "baidu-asr", "dictionary"),
             f"{where}.engine is unsupported")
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
    _require(isinstance(languages, list) and 1 <= len(languages) <= 256 and
             all(_plain(item, 64) and item.strip() for item in languages) and len(set(languages)) == len(languages),
             f"{where}.languages must contain non-blank strings")
    speech = engine in MODELS or engine == "baidu-asr"
    expected = {"offline", "lan"} if engine in MODELS else {"offline"} if engine == "dictionary" else {"cloud"}
    _require(set(runtimes) == expected and capabilities == ["speech_recognition" if speech else "translation"],
             f"{where} does not match engine capabilities")
    allowed = MODELS.get(engine, TARGETS if engine == "deepl" else {"zh-CN": "zh-CN"})
    _require(engine == "dictionary" or all(lang in allowed for lang in languages),
             f"{where} contains an unsupported language")
    return value


def _normalized_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    return dict(manifest, capabilities=sorted(manifest["capabilities"]), runtime=sorted(manifest["runtime"]),
                description=manifest.get("description", ""), languages=manifest.get("languages", []))


def validate_entry(value: Any, expected_channel: str, where: str) -> Entry:
    _require(isinstance(value, dict), f"{where} must be an object")
    required = {"channel", "downloadUrl", "sha256", "sizeBytes", "manifest", "verifiedAt",
                "verifiedDevices"}
    _require(set(value) == required, f"{where} has missing or unexpected fields")
    channel = value["channel"]
    _require(channel in CHANNELS and channel == expected_channel, f"{where}.channel does not match its channel file")
    url = _https_url(value["downloadUrl"], f"{where}.downloadUrl")
    digest = value["sha256"]
    _require(isinstance(digest, str) and SHA256_RE.fullmatch(digest) is not None, f"{where}.sha256 is invalid")
    size = value["sizeBytes"]
    _require(type(size) is int and 1 <= size <= MAX_PACKAGE_BYTES, f"{where}.sizeBytes is out of range")
    manifest = validate_manifest(value["manifest"], f"{where}.manifest")
    _require(channel != "stable" or "-" not in manifest["version"].split("+")[0],
             f"{where} is a pre-release in the stable channel")
    verified_at = value["verifiedAt"]
    _require(isinstance(verified_at, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", verified_at),
             f"{where}.verifiedAt must use YYYY-MM-DD")
    try:
        date.fromisoformat(verified_at)
    except ValueError as error:
        raise IndexValidationError(f"{where}.verifiedAt is not a date") from error
    devices = value["verifiedDevices"]
    _require(isinstance(devices, list) and bool(devices) and all(d in ("android", "quest", "pico") for d in devices)
             and len(devices) == len(set(devices)), f"{where}.verifiedDevices is invalid")
    return Entry(channel, manifest, url, digest.lower(), size, verified_at, tuple(devices))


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


def check_graph(encoded: Any) -> None:
    _require(isinstance(encoded, str), "missing graph")
    try:
        compressed = base64.b64decode(encoded, validate=True)
        inflater = zlib.decompressobj()
        graph = inflater.decompress(compressed, 512_001)
    except (ValueError, binascii.Error, zlib.error) as error:
        raise IndexValidationError("invalid graph") from error
    _require(len(graph) <= 512_000 and inflater.eof and not inflater.unused_data and
             hashlib.sha256(graph).hexdigest() == GRAPH_DIGEST, "unsupported graph")


def validate_package(data: bytes, expected: Entry) -> None:
    _require(len(data) == expected.size_bytes <= MAX_PACKAGE_BYTES, "incorrect package length")
    _require(hashlib.sha256(data).hexdigest() == expected.sha256, "package SHA-256 mismatch")
    package = parse_data(data, "package")
    _require(isinstance(package, dict) and set(package) == {"format", "manifest", "config"} and
             type(package["format"]) is int and package["format"] == 1, "invalid package fields or format")
    manifest = validate_manifest(package["manifest"], "package.manifest")
    _require(_normalized_manifest(manifest) == _normalized_manifest(expected.manifest), "manifest mismatch")
    config = package["config"]
    _require(isinstance(config, dict), "missing config")
    engine = manifest["engine"]
    languages = manifest["languages"]
    if engine in MODELS:
        fields = {"models"} if engine == "vosk" else {"models", "graph"}
        _require(set(config) == fields and config["models"] == [MODELS[engine][tag] for tag in languages],
                 "model selection mismatch")
        if engine == "wetype-ctc":
            check_graph(config["graph"])
    elif engine == "baidu-asr":
        _require(config == {"devPid": 1537}, "unsupported speech configuration")
    elif engine == "deepl":
        targets = config.get("targets")
        _require(set(config) == {"targets"} and isinstance(targets, dict) and set(targets) == set(languages) and
                 all(value in TARGETS[tag] for tag, value in targets.items()), "unsupported translation targets")
    else:
        terms = config.get("translations")
        _require(set(config) == {"translations"} and isinstance(terms, dict) and set(terms) == set(languages),
                 "dictionary languages do not match")
        for table in terms.values():
            _require(isinstance(table, dict) and 1 <= len(table) <= 4096 and
                     all(_plain(key, 1024) and key.strip() and _plain(value, 4096) and value.strip()
                         for key, value in table.items()), "invalid dictionary entries")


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
    with opener.open(request, timeout=30) as response:
        _require(response.status == 200, "download did not return a complete response")
        _require(response.headers.get("Content-Encoding", "identity").lower() == "identity",
                 "unexpected download encoding")
        length = response.headers.get("Content-Length")
        if length is not None:
            _require(length.lstrip("0") == str(entry.size_bytes), "download Content-Length mismatch")
        data = response.read(entry.size_bytes + 1)
        if length is not None and len(data) < entry.size_bytes:
            raise ConnectionError("incomplete download")
    validate_package(data, entry)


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
                        help="verify downloads, manifests, data and SHA-256")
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
            print(f"Verified {count} active extension packages")
        return 0
    except (IndexValidationError, OSError, urllib.error.URLError) as error:
        print(f"Index validation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
