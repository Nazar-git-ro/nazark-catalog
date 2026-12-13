#!/usr/bin/env python3
import json
import fnmatch
import hashlib
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "catalog" / "catalog.json"


def fetch_json(url):
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"Metadata URL must use HTTPS: {url}")
    result = subprocess.run(
        [
            "curl", "--fail", "--location", "--silent", "--show-error",
            "--connect-timeout", "30", "--max-time", "60",
            "--user-agent", "NazarkCatalogUpdater/1.0", url,
        ],
        capture_output=True,
        check=True,
    )
    value = json.loads(result.stdout.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Metadata must be a JSON object: {url}")
    return value


def version_from_metadata(metadata):
    version = (
        metadata.get("productVersion")
        or metadata.get("LATEST_FIREFOX_VERSION")
        or metadata.get("version")
    )
    if version:
        return str(version).split(",", 1)[0].strip()
    releases = metadata.get("releases") or metadata.get("versions") or []
    if releases:
        release = next((item for item in releases if item.get("fraction") == 1), releases[0])
        return release.get("version")
    return None


def download_sha256(url):
    with tempfile.TemporaryDirectory(prefix="nazark-catalog-") as directory:
        target = Path(directory) / "download"
        subprocess.run(
            [
                "curl", "--fail", "--location", "--silent", "--show-error",
                "--connect-timeout", "30", "--max-time", "3600",
                "--user-agent", "NazarkCatalogUpdater/1.0",
                "--output", str(target), url,
            ],
            check=True,
        )
        if target.stat().st_size > 2 * 1024 * 1024 * 1024:
            raise ValueError(f"Package download exceeds 2 GB: {url}")
        digest = hashlib.sha256()
        with target.open("rb") as package_file:
            for chunk in iter(lambda: package_file.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()


def latest_from_github(package):
    repo = package.get("github_release")
    pattern = package.get("github_asset_pattern", "*")
    if not repo:
        return None
    release = fetch_json(f"https://api.github.com/repos/{repo}/releases/latest")
    assets = [
        asset for asset in release.get("assets", [])
        if fnmatch.fnmatch(asset.get("name", ""), pattern)
    ]
    if len(assets) != 1:
        raise ValueError(f"Expected exactly one GitHub asset matching {pattern!r} for {package['id']}")
    asset = assets[0]
    digest = asset.get("digest", "")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise ValueError(f"GitHub release asset has no SHA-256 digest: {asset.get('name')}")
    return {
        "version": release.get("tag_name") or release.get("name"),
        "url": asset["browser_download_url"],
        "sha256": digest.removeprefix("sha256:"),
        "size_mb": round(asset["size"] / 1024 / 1024, 1),
    }


def main():
    packages = json.loads(CATALOG.read_text())
    changed = []
    for package in packages:
        source = package.get("version_url")
        metadata = fetch_json(source) if source else latest_from_github(package)
        if not metadata:
            continue
        version = str(version_from_metadata(metadata) or "").strip()
        if not version:
            raise ValueError(f"Invalid version metadata for {package['id']}")
        download_url = str(
            package.get("url") if package.get("preserve_download_url")
            else metadata.get("url") or package.get("url", "")
        ).strip()
        if urlparse(download_url).scheme != "https" or not urlparse(download_url).netloc:
            raise ValueError(f"Download URL must use HTTPS for {package['id']}")
        checksum = str(metadata.get("sha256") or metadata.get("sha256hash") or "").strip().lower()
        if package.get("preserve_download_url") and package.get("sha256_from_download"):
            checksum = ""
        version_changed = package.get("version") != version
        url_changed = package.get("url") != download_url
        valid_checksum = re.fullmatch(r"[a-f0-9]{64}", checksum)
        if not valid_checksum and package.get("sha256_from_download"):
            previous_checksum = str(package.get("sha256", "")).strip().lower()
            if version_changed or url_changed or not re.fullmatch(r"[a-f0-9]{64}", previous_checksum):
                checksum = download_sha256(download_url)
            else:
                checksum = previous_checksum
        if not version or not download_url or not re.fullmatch(r"[a-f0-9]{64}", checksum):
            raise ValueError(f"Invalid version metadata for {package['id']}")
        updates = {"version": version, "url": download_url, "sha256": checksum}
        if metadata.get("size_mb") is not None:
            updates["size_mb"] = metadata["size_mb"]
        if any(package.get(key) != value for key, value in updates.items()):
            package.update(updates)
            if version_changed:
                package["version_updated_at"] = (
                    datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
                )
            changed.append(f"{package['id']} -> {version}")
    if changed:
        CATALOG.write_text(json.dumps(packages, indent=2, ensure_ascii=False) + "\n")
    print("\n".join(changed) if changed else "Catalog is already current.")


if __name__ == "__main__":
    main()
