import hashlib
import json
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import validate_index as validator


class IndexValidatorTest(unittest.TestCase):
    def test_empty_template_index_is_valid(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual([], validator.load_index(root))

    def test_rejects_duplicate_extension_id_across_channels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "channels").mkdir()
            (root / "index.json").write_text(json.dumps({
                "schemaVersion": 1,
                "channels": {name: f"channels/{name}.json" for name in validator.CHANNELS},
            }), encoding="utf-8")
            entry = self.index_entry()
            for channel in validator.CHANNELS:
                channel_entries = [dict(entry, channel=channel)] if channel != "archived" else []
                (root / "channels" / f"{channel}.json").write_text(json.dumps({
                    "schemaVersion": 1, "channel": channel, "entries": channel_entries,
                }), encoding="utf-8")
            with self.assertRaisesRegex(validator.IndexValidationError, "duplicate extension id"):
                validator.load_index(root)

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
            validator.validate_package_archive(archive_path, entry)

    def test_package_archive_rejects_manifest_mismatch_and_bad_checksum(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "sample.pocketoscx"
            self.write_package(archive_path, name="Different")
            entry = validator.validate_entry(self.index_entry(), "experimental", "entry")
            with self.assertRaisesRegex(validator.IndexValidationError, "does not match"):
                validator.validate_package_archive(archive_path, entry)

            self.write_package(archive_path, corrupt_checksum=True)
            with self.assertRaisesRegex(validator.IndexValidationError, "checksum mismatch"):
                validator.validate_package_archive(archive_path, entry)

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
        import io

        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as apk:
            apk.writestr("AndroidManifest.xml", b"binary manifest placeholder")
        return output.getvalue()


if __name__ == "__main__":
    unittest.main()
