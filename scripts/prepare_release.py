from __future__ import annotations

import argparse
from pathlib import Path

if __package__:
    from .build_release import artifact_basename, validate_release_archive
else:
    from build_release import artifact_basename, validate_release_archive


PLATFORMS = (("windows-x64", ".exe"), ("linux-x64", ""))


def prepare_release_assets(assets_dir: Path, tag: str, local_version: str) -> list[Path]:
    normalized_tag = tag.strip()
    normalized_version = local_version.strip()
    if normalized_tag != normalized_version:
        raise RuntimeError(f"release tag {normalized_tag!r} does not match VERSION {normalized_version!r}")

    expected_archives = {
        f"{artifact_basename(normalized_version, platform_tag)}.zip" for platform_tag, _ in PLATFORMS
    }
    actual_archives = {path.name for path in assets_dir.glob("*.zip")}
    if actual_archives != expected_archives:
        raise RuntimeError(f"unexpected release assets: archives={sorted(actual_archives)!r}")

    archives = []
    for platform_tag, executable_suffix in PLATFORMS:
        basename = artifact_basename(normalized_version, platform_tag)
        archive = assets_dir / f"{basename}.zip"
        executable_name = f"{basename}{executable_suffix}"
        if not archive.is_file():
            raise RuntimeError(f"missing release asset for {platform_tag}")

        # 只读取压缩包目录信息，防止误打包配置/数据；不读取媒体或二进制内容做完整性校验。
        validate_release_archive(archive, basename, executable_name)
        archives.append(archive)
    return archives


def main() -> int:
    parser = argparse.ArgumentParser(description="Check release asset names and archive entries without content scans.")
    parser.add_argument("--assets-dir", type=Path, required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--version-file", type=Path, default=Path("VERSION"))
    args = parser.parse_args()

    version = args.version_file.read_text(encoding="utf-8").strip()
    archives = prepare_release_assets(args.assets_dir.resolve(), args.tag, version)
    print(f"Release assets ready: {', '.join(path.name for path in archives)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
