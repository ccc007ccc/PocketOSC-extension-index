import hashlib
import http.client
import json
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import validate_index as validator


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
        for field in ("engine", "languages", "license", "author", "sourceUrl", "minAppVersion"):
            manifest = entry["manifest"].copy()
            del manifest[field]
            with self.subTest(field=field), self.assertRaises(validator.IndexValidationError):
                validator.validate_entry(dict(entry, manifest=manifest), "experimental", "entry")
        for invalid in (dict(downloadUrl="https://me@example.org/file"), dict(sizeBytes=True),
                        dict(verifiedAt="2026-02-29"), dict(verifiedDevices=["unknown"]),
                        dict(verifiedDevices=["quest", "quest"]), dict(signerSha256="unknown")):
            with self.subTest(invalid=invalid), self.assertRaises(validator.IndexValidationError):
                validator.validate_entry(dict(entry, **invalid), "experimental", "entry")
        for invalid in (dict(id="builtin.fallback"), dict(version="1.0.0-01"), dict(engine="custom"), dict(packageName="other"), dict(apiVersion=True),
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
        with patch.object(validator, "validate_package") as validate:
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

    def test_rejects_non_https_url_and_unsupported_api(self):
        entry = self.index_entry()
        with self.assertRaisesRegex(validator.IndexValidationError, "must use HTTPS"):
            validator.validate_entry(dict(entry, downloadUrl="http://example.org/a.pocketoscx"),
                                     "experimental", "entry")
        manifest = dict(entry["manifest"], apiVersion=2)
        with self.assertRaisesRegex(validator.IndexValidationError, "apiVersion is unsupported"):
            validator.validate_manifest(manifest, "manifest")

    def check_package(self, data, manifest=None):
        raw = self.index_entry()
        if manifest is not None:
            raw["manifest"] = manifest
        raw.update(sizeBytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        entry = validator.validate_entry(raw, "experimental", "entry")
        validator.validate_package(data, entry)

    def test_submission_guide_contains_a_valid_importable_dictionary(self):
        guide = (SCRIPT_DIR.parent / "docs" / "submission.zh-CN.md").read_text(encoding="utf-8")
        data = guide.split("```json\n", 1)[1].split("```", 1)[0].encode("utf-8")
        package = validator.parse_data(data, "dictionary example")
        self.check_package(data, package["manifest"])
        self.assertEqual("你好", package["config"]["translations"]["zh"]["hello"])

    def test_data_package_needs_exact_manifest_model_and_fields(self):
        manifest = self.index_entry()["manifest"]
        package = {"format": 1, "manifest": manifest, "config": {"models": ["vosk-model-small-en-us-0.15"]}}
        data = json.dumps(package).encode()
        self.check_package(data)
        for invalid in [dict(format=True), dict(manifest=dict(manifest, name="other")),
                        dict(config={"models": ["unknown"]}), dict(code="run"),
                        dict(config=dict(package["config"], url="https://example.org/model"))]:
            with self.subTest(invalid=invalid), self.assertRaises(validator.IndexValidationError):
                self.check_package(json.dumps(dict(package, **invalid)).encode())
        for bad in [b"PK\\x03\\x04extension.apk", b"{}", b"\\xff", data + b"{}", b'{"format":1,' + data[1:],
                    data.replace(b'"format": 1', b'"format": 1.0'), b" " * 524289, b"[" * 10000]:
            with self.assertRaises(validator.IndexValidationError):
                self.check_package(bad)

    def test_all_engine_specific_configs(self):
        base = self.index_entry()["manifest"]
        for engine, speech, languages, valid, invalid in [
            ("dictionary", False, ["zh"], {"translations": {"zh": {"hello": "你好"}}}, {"translations": {"zh": {}}}),
            ("baidu-asr", True, ["zh-CN"], {"devPid": 1537}, {"devPid": 1}),
            ("deepl", False, ["en"], {"targets": {"en": "EN-US"}}, {"targets": {"en": "XX"}}),
        ]:
            manifest = dict(base, engine=engine, languages=languages, capabilities=["speech_recognition" if speech else "translation"],
                            runtime=["offline" if engine == "dictionary" else "cloud"])
            def package(config):
                return json.dumps({"format": 1, "manifest": manifest, "config": config}).encode()
            self.check_package(package(valid), manifest)
            with self.assertRaises(validator.IndexValidationError):
                self.check_package(package(invalid), manifest)
            with self.assertRaises(validator.IndexValidationError):
                self.check_package(package(dict(valid, secret="abc")), manifest)

    def test_graph_and_model_are_pinned(self):
        manifest = dict(self.index_entry()["manifest"], engine="wetype-ctc", languages=["zh-CN"])
        for graph in ("bad", "eJzLSM3JyQcABiwCFQ==", True, "A" * 300000):
            package = {"format": 1, "manifest": manifest, "config": {"models": ["wetype-20260710"], "graph": graph}}
            with self.assertRaises(validator.IndexValidationError):
                self.check_package(json.dumps(package).encode(), manifest)

    @staticmethod
    def index_entry():
        return {
            "channel": "experimental",
            "downloadUrl": "https://example.org/sample.pocketoscx",
            "sha256": "a" * 64,
            "sizeBytes": 123,
            "verifiedAt": "2026-12-01",
            "verifiedDevices": ["android"],
            "manifest": {
                "id": "org.example.speech",
                "name": "Speech extension",
                "version": "1.2.3",
                "engine": "vosk",
                "apiVersion": 1,
                "capabilities": ["speech_recognition"],
                "runtime": ["offline", "lan"],
                "languages": ["en-US"],
                "license": "MIT",
                "author": "Example",
                "minAppVersion": "0.6.8",
                "sourceUrl": "https://example.org/source",
            },
        }


if __name__ == "__main__":
    unittest.main()
