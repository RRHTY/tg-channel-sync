import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts.build_release import (
    artifact_basename,
    create_release_archive,
    detect_platform_tag,
    parse_bundle_smoke_output,
    run_binary_smoke,
    validate_release_archive,
)
from scripts.prepare_release import prepare_release_assets


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ReleaseBuildTests(unittest.TestCase):
    def test_detects_supported_x64_platforms(self):
        self.assertEqual(detect_platform_tag("win32", "AMD64", 64), "windows-x64")
        self.assertEqual(detect_platform_tag("linux", "x86_64", 64), "linux-x64")

    def test_rejects_unsupported_platform_or_architecture(self):
        with self.assertRaisesRegex(RuntimeError, "unsupported platform"):
            detect_platform_tag("darwin", "arm64", 64)
        with self.assertRaisesRegex(RuntimeError, "64-bit x64"):
            detect_platform_tag("linux", "aarch64", 64)

    def test_artifact_name_includes_version_and_platform(self):
        self.assertEqual(
            artifact_basename("v0.5.2", "windows-x64"),
            "tg-channel-sync-v0.5.2-windows-x64",
        )

    def test_bundle_smoke_output_must_report_expected_version(self):
        valid = 'BUNDLE_SMOKE_OK {"version": "v0.5.2", "static_index": true}'
        self.assertEqual(parse_bundle_smoke_output(valid, "v0.5.2")["version"], "v0.5.2")

        with self.assertRaisesRegex(RuntimeError, "reported version"):
            parse_bundle_smoke_output(
                'BUNDLE_SMOKE_OK {"version": "unknown", "static_index": true}',
                "v0.5.2",
            )

    def test_smoke_runs_built_binary_without_extracting_an_archive(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / 'temp') as folder:
            root = Path(folder)
            binary = root / 'app.exe'
            binary.write_bytes(b'fixture')
            (root / 'config.json').write_text('{}', encoding='utf-8')
            for name in ('data/logs', 'data/sessions', 'temp'):
                (root / name).mkdir(parents=True, exist_ok=True)
            output = 'BUNDLE_SMOKE_OK {"version":"v0.5.2"}'
            with patch('scripts.build_release.subprocess.run', return_value=SimpleNamespace(stdout=output)) as run, \
                 patch.object(zipfile.ZipFile, 'extractall', side_effect=AssertionError('不能重复解压')):
                self.assertEqual(run_binary_smoke(binary, 'v0.5.2'), output)
            self.assertEqual(run.call_args.args[0], [str(binary), '--bundle-smoke'])

    def test_archive_contains_only_named_directory_and_binary(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "temp") as temp_dir:
            root = Path(temp_dir)
            binary = root / "tg-channel-sync-v0.5.2-linux-x64"
            binary.write_bytes(b"binary")
            archive = root / "tg-channel-sync-v0.5.2-linux-x64.zip"

            create_release_archive(binary, archive, "tg-channel-sync-v0.5.2-linux-x64")
            result = validate_release_archive(
                archive,
                "tg-channel-sync-v0.5.2-linux-x64",
                "tg-channel-sync-v0.5.2-linux-x64",
            )

            self.assertEqual(result["binary_size"], 6)
            with zipfile.ZipFile(archive) as package:
                self.assertEqual(
                    package.namelist(),
                    [
                        "tg-channel-sync-v0.5.2-linux-x64/",
                        "tg-channel-sync-v0.5.2-linux-x64/tg-channel-sync-v0.5.2-linux-x64",
                    ],
                )
                mode = package.getinfo(package.namelist()[1]).external_attr >> 16
                self.assertTrue(mode & 0o111)

    def test_archive_validation_rejects_extra_files(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "temp") as temp_dir:
            archive = Path(temp_dir) / "bad.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("release/app", b"binary")
                package.writestr("release/config.json", b"{}")

            with self.assertRaisesRegex(RuntimeError, "unexpected archive entries"):
                validate_release_archive(archive, "release", "app")

    def test_prepare_release_checks_names_without_reading_archive_contents(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "temp") as temp_dir:
            root = Path(temp_dir)
            expected_names = []
            for platform_tag, suffix in (("windows-x64", ".exe"), ("linux-x64", "")):
                basename = artifact_basename("v0.5.2", platform_tag)
                binary = root / f"{basename}{suffix}"
                binary.write_bytes(platform_tag.encode())
                archive = root / f"{basename}.zip"
                create_release_archive(binary, archive, basename)
                expected_names.append(archive.name)

            with patch.object(zipfile.ZipFile, 'open', side_effect=AssertionError('不能解压做完整性校验')):
                archives = prepare_release_assets(root, "v0.5.2", "v0.5.2")
            self.assertEqual([path.name for path in archives], expected_names)
            self.assertFalse(list(root.glob('*.sha256')))
            self.assertFalse((root / 'SHA256SUMS.txt').exists())

    def test_prepare_release_rejects_tag_version_mismatch(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "temp") as temp_dir:
            with self.assertRaisesRegex(RuntimeError, "does not match VERSION"):
                prepare_release_assets(Path(temp_dir), "v0.5.2", "v0.5.1")

    def test_prepare_release_rejects_unexpected_archives(self):
        with tempfile.TemporaryDirectory(dir=PROJECT_ROOT / "temp") as temp_dir:
            root = Path(temp_dir)
            (root / "unexpected.zip").write_bytes(b"extra")

            with self.assertRaisesRegex(RuntimeError, "unexpected release assets"):
                prepare_release_assets(root, "v0.5.2", "v0.5.2")


if __name__ == "__main__":
    unittest.main()
