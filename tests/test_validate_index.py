import hashlib
import http.client
import json
import io
import struct
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import validate_index as validator
from apk_checks import validate_android_manifest, validate_arm64


class IndexValidatorTest(unittest.TestCase):
    def catalog(self, root, records):
        (root / "channels").mkdir(exist_ok=True)
        (root / "index.json").write_text(json.dumps({
            "schemaVersion": 1,
            "channels": {name: f"channels/{name}.json" for name in validator.CHANNELS},
        }), encoding="utf-8")
        for channel in validator.CHANNELS:
            (root / "channels" / f"{channel}.json").write_text(json.dumps({
                "schemaVersion": 1, "channel": channel, "entries": records.get(channel, []),
            }), encoding="utf-8")

    def test_repository_catalog_is_valid_at_any_size(self):
        validator.load_index(Path(__file__).resolve().parents[1])

    def test_first_publication_does_not_break_the_empty_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.catalog(root, {})
            self.assertEqual([], validator.load_index(root))
            self.catalog(root, {"experimental": [self.index_entry()]})
            self.assertEqual("org.example.speech", validator.load_index(root)[0].manifest["id"])

    def test_rejects_duplicate_extension_id_across_channels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry = self.index_entry()
            self.catalog(root, {"experimental": [entry], "stable": [dict(entry, channel="stable")]})
            with self.assertRaisesRegex(validator.IndexValidationError, "duplicate extension id"):
                validator.load_index(root)

    def test_rejects_ambiguous_versions_and_incomplete_distribution_records(self):
        entry = self.index_entry()
        for field in ("serviceClass", "packageName", "license", "author", "sourceUrl", "minAppVersion"):
            manifest = entry["manifest"].copy()
            del manifest[field]
            with self.subTest(field=field), self.assertRaises(validator.IndexValidationError):
                validator.validate_entry(dict(entry, manifest=manifest), "experimental", "entry")
        for invalid in (dict(downloadUrl="https://me@example.org/file"), dict(sizeBytes=True),
                        dict(verifiedAt="2026-02-29"), dict(verifiedDevices=["unknown"]),
                        dict(verifiedDevices=["quest", "quest"]), dict(signerSha256="unknown")):
            with self.subTest(invalid=invalid), self.assertRaises(validator.IndexValidationError):
                validator.validate_entry(dict(entry, **invalid), "experimental", "entry")
        for invalid in (dict(id="builtin.fallback"), dict(version="1.0.0-01"), dict(apiVersion=True),
                        dict(version="1.2.3-alpha.01"), dict(sourceUrl="https://"), dict(languages=["en", "en"])):
            with self.subTest(invalid=invalid), self.assertRaises(validator.IndexValidationError):
                validator.validate_manifest(dict(entry["manifest"], **invalid), "manifest")

    def test_retries_only_delivery_failures_and_preserves_archived_records(self):
        raw = self.index_entry()
        active = validator.validate_entry(raw, "experimental", "entry")
        archived = validator.validate_entry(dict(raw, channel="archived"), "archived", "entry")
        with patch.object(validator.time, "sleep"), patch.object(validator, "verify_download") as download:
            download.side_effect = [TimeoutError(), None]
            self.assertEqual([], validator.check_downloads([active, archived], 3))
            self.assertEqual(2, download.call_count)
            download.side_effect = TimeoutError()
            self.assertEqual(["org.example.speech"], validator.check_downloads([active], 3))
            self.assertEqual(5, download.call_count)

    @patch.object(validator, "_public_download")
    @patch.object(validator.urllib.request, "build_opener")
    @patch.object(validator.time, "sleep")
    def test_partial_responses_retry_and_do_not_interrupt_other_checks(self, sleep, opener, public):
        entry = validator.validate_entry(self.index_entry(), "experimental", "entry")
        partial = io.BytesIO(b"prefix")
        partial.status = 200
        partial.headers = {"Content-Length": str(entry.size_bytes)}
        opened = opener.return_value.open
        data = b"next extension"
        complete = io.BytesIO(data)
        complete.status = 200
        complete.headers = {"Content-Length": str(len(data))}
        raw = self.index_entry()
        raw["manifest"]["id"] = "org.example.next"
        raw.update(sizeBytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        next_entry = validator.validate_entry(raw, "experimental", "entry")
        opened.side_effect = [partial, http.client.IncompleteRead(b"partial"), http.client.BadStatusLine("invalid"),
                              complete]
        with patch.object(validator, "validate_package_archive") as validate:
            self.assertEqual([entry.manifest["id"]], validator.check_downloads([entry, next_entry], 3))
            validate.assert_called_once()
            self.assertEqual(next_entry, validate.call_args.args[1])
        self.assertEqual(4, opened.call_count)
        self.assertEqual(2, sleep.call_count)
        self.assertTrue(partial.closed and complete.closed)
        self.assertEqual("identity", opened.call_args.args[0].get_header("Accept-encoding"))

    @patch.object(validator, "_public_download")
    @patch.object(validator.urllib.request, "build_opener")
    def test_invalid_headers_and_digests_do_not_retry(self, opener, public):
        entry = validator.validate_entry(self.index_entry(), "experimental", "entry")
        for headers in ({"Content-Length": "999"}, {"Content-Encoding": "gzip"}, {}):
            response = io.BytesIO(b"x" * entry.size_bytes)
            response.status = 200
            response.headers = headers
            opened = opener.return_value.open
            opened.reset_mock()
            opened.return_value = response
            self.assertEqual([entry.manifest["id"]], validator.check_downloads([entry], 3))
            opened.assert_called_once()
            self.assertTrue(response.closed)

    def test_incompatible_archive_methods_are_rejected(self):
        info = zipfile.ZipInfo("extension.apk")
        for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            info.compress_type = method
            validator._check_zip_method(info)
        for method in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            info.compress_type = method
            with self.assertRaises(validator.IndexValidationError):
                validator._check_zip_method(info)
        info.compress_type = zipfile.ZIP_STORED
        info.flag_bits = 1
        with self.assertRaises(validator.IndexValidationError):
            validator._check_zip_method(info)

    def test_binary_manifest_fields_must_belong_to_the_extension_service(self):
        manifest = self.index_entry()["manifest"]
        dump = """
        E: manifest (line=1)
          A: package="org.example.speech" (Raw: "org.example.speech")
          A: android:versionCode(0x0101021b)=12
          A: android:versionName(0x0101021c)="1.2.3"
          E: application (line=2)
            E: service (line=3)
              A: android:name=".ExtensionService"
              A: android:exported=true
              E: intent-filter
                E: action
                  A: android:name="io.pocketosc.extension.BIND"
        """
        validate_android_manifest(dump, manifest)
        for invalid in (dump.replace("exported=true", "exported=false"), dump.replace("1.2.3", "1.2.4"),
                        dump.replace("BIND", "OTHER"), dump.replace("E: service", "E: receiver"),
                        dump.replace("E: service", "A: android:debuggable=true\n            E: service")):
            with self.assertRaises(validator.IndexValidationError):
                validate_android_manifest(invalid, manifest)

    def test_arm64_load_alignment(self):
        elf = bytearray(120)
        elf[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<HH", elf, 16, 3, 183)
        struct.pack_into("<Q", elf, 32, 64)
        struct.pack_into("<HH", elf, 54, 56, 1)
        struct.pack_into("<I", elf, 64, 1)
        struct.pack_into("<Q", elf, 112, 16384)
        validate_arm64(io.BytesIO(elf), 120)
        struct.pack_into("<Q", elf, 112, 4096)
        with self.assertRaises(validator.IndexValidationError):
            validate_arm64(io.BytesIO(elf), 120)

    def test_rejects_non_https_url_and_unsupported_api(self):
        entry = self.index_entry()
        with self.assertRaisesRegex(validator.IndexValidationError, "must use HTTPS"):
            validator.validate_entry(dict(entry, downloadUrl="http://example.org/a.pocketoscx"),
                                     "experimental", "entry")
        manifest = dict(entry["manifest"], apiVersion=2)
        with self.assertRaisesRegex(validator.IndexValidationError, "apiVersion is unsupported"):
            validator.validate_manifest(manifest, "manifest")

    def test_package_archive_matches_manifest_and_checksums(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "sample.pocketoscx"
            self.write_package(archive_path)
            entry = validator.validate_entry(self.index_entry(), "experimental", "entry")
            validator.validate_package_archive(archive_path, entry, verify_apk=False)

    def test_package_archive_rejects_manifest_mismatch_and_bad_checksum(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "sample.pocketoscx"
            self.write_package(archive_path, name="Different")
            entry = validator.validate_entry(self.index_entry(), "experimental", "entry")
            with self.assertRaisesRegex(validator.IndexValidationError, "does not match"):
                validator.validate_package_archive(archive_path, entry, verify_apk=False)

            self.write_package(archive_path, corrupt_checksum=True)
            with self.assertRaisesRegex(validator.IndexValidationError, "checksum mismatch"):
                validator.validate_package_archive(archive_path, entry, verify_apk=False)

    def test_rejects_unsafe_zip_names(self):
        for name in ("../manifest.json", "/manifest.json", "dir/../manifest.json", "dir\\manifest.json"):
            self.assertFalse(validator._safe_zip_name(name), name)
        self.assertTrue(validator._safe_zip_name("licenses/MIT.txt"))

    @staticmethod
    def index_entry():
        return {
            "channel": "experimental",
            "downloadUrl": "https://example.org/sample.pocketoscx",
            "sha256": "a" * 64,
            "sizeBytes": 123,
            "signerSha256": "b" * 64,
            "verifiedAt": "2026-12-01",
            "verifiedDevices": ["android"],
            "manifest": {
                "id": "org.example.speech",
                "name": "Speech extension",
                "version": "1.2.3",
                "packageName": "org.example.speech",
                "serviceClass": "org.example.speech.ExtensionService",
                "apiVersion": 1,
                "capabilities": ["speech_recognition"],
                "runtime": ["offline"],
                "languages": ["en-US"],
                "license": "MIT",
                "author": "Example",
                "minAppVersion": "0.6.7",
                "sourceUrl": "https://example.org/source",
            },
        }

    def write_package(self, path, name="Speech extension", corrupt_checksum=False):
        manifest = dict(self.index_entry()["manifest"], name=name)
        manifest_bytes = json.dumps(manifest, separators=(",", ":")).encode()
        apk_bytes = self.make_apk()
        checksums = {
            "manifest.json": hashlib.sha256(manifest_bytes).hexdigest(),
            "extension.apk": hashlib.sha256(apk_bytes).hexdigest(),
        }
        if corrupt_checksum:
            checksums["extension.apk"] = "0" * 64
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("manifest.json", manifest_bytes)
                archive.writestr("extension.apk", apk_bytes)
                archive.writestr("checksums.json", json.dumps(checksums).encode())

    @staticmethod
    def make_apk():
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as apk:
            apk.writestr("AndroidManifest.xml", b"binary manifest placeholder")
        return output.getvalue()


if __name__ == "__main__":
    unittest.main()
