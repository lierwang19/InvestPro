#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate update manifest (latest.json), extract release notes, and publish to CNB Releases."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests

DEFAULT_CNB_REPO = "ds_investpro/InvestPro"
DEFAULT_GITHUB_REPO = "lierwang19/InvestPro"
DEFAULT_CNB_API_BASE = "https://api.cnb.cool"
_ALLOWED_CNB_VERIFY_HOSTS = frozenset({"api.cnb.cool", "cnb.cool"})

ASSET_PLATFORM_MAP = {
    "InvestPro-Setup-Windows-x64.exe": "win64",
    "InvestPro-macOS-arm64.dmg": "mac_arm64",
    "InvestPro-macOS-x64.dmg": "mac_x64",
}

CHUNK_SIZE = 1024 * 1024


def _normalize_tag_and_version(tag: str) -> tuple[str, str]:
    raw = tag.strip()
    if not raw:
        raise ValueError("Tag must not be empty")
    if raw[0] in ("v", "V"):
        return raw, raw[1:]
    return f"v{raw}", raw


def _sha256_and_size(file_path: Path) -> tuple[str, int]:
    hasher = hashlib.sha256()
    total = 0
    with open(file_path, "rb") as fp:
        while True:
            chunk = fp.read(CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            hasher.update(chunk)
    return hasher.hexdigest(), total


def _discover_installers(artifacts_dir: Path) -> list[tuple[str, Path]]:
    found: dict[str, Path] = {}
    if not artifacts_dir.is_dir():
        raise FileNotFoundError(f"Artifacts directory not found: {artifacts_dir}")
    for path in sorted(artifacts_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.name in ASSET_PLATFORM_MAP:
            found[path.name] = path
    return [(name, found[name]) for name in sorted(found)]


def extract_tag_release_notes(markdown: str, tag: str) -> str:
    """Extract the section in RELEASE_NOTES.md matching the exact given tag."""
    norm_tag, version = _normalize_tag_and_version(tag)
    pattern = re.compile(
        rf"^##\s+.*(?<![0-9A-Za-z._-])(?:{re.escape(norm_tag)}|{re.escape(version)})(?![0-9A-Za-z._-]).*$",
        re.MULTILINE,
    )
    match = pattern.search(markdown)
    if not match:
        return f"## InvestPro {norm_tag}\n\n完整更新说明请查看仓库中的 docs/RELEASE_NOTES.md。"

    start = match.start()
    rest = markdown[match.end():]
    end_match = re.search(r"^(?:---\s*$|##\s+)", rest, re.MULTILINE)
    section = markdown[start:match.end() + (end_match.start() if end_match else len(rest))]
    return section.strip()


def _validate_cnb_verify_url(verify_url: str, api_base: str) -> str:
    """Validate CNB verify_url before sending the Authorization Bearer header."""
    if not isinstance(verify_url, str) or not verify_url:
        raise ValueError("Missing CNB verify_url")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in verify_url):
        raise ValueError("Invalid control character in CNB verify_url")
    if verify_url.startswith(("http://", "https://", "//")):
        resolved = f"https:{verify_url}" if verify_url.startswith("//") else verify_url
    else:
        resolved = urljoin(api_base.rstrip("/") + "/", verify_url.lstrip("/"))
    if verify_url.startswith("//"):
        raise ValueError(f"Refusing protocol-relative CNB verify_url: {verify_url!r}")
    parsed = urlsplit(resolved)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Refusing non-HTTPS CNB verify_url: {resolved!r}")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("Refusing CNB verify_url containing userinfo")
    if parsed.port not in (None, 443):
        raise ValueError(f"Refusing non-443 port in CNB verify_url: {parsed.port!r}")
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in _ALLOWED_CNB_VERIFY_HOSTS:
        raise ValueError(f"Refusing CNB verify_url outside allowlist: {host!r}")
    return resolved


def generate_manifest(
    *,
    tag: str,
    notes_file: Path | None,
    artifacts_dir: Path,
    cnb_repo: str = DEFAULT_CNB_REPO,
    github_repo: str = DEFAULT_GITHUB_REPO,
    output_path: Path,
    published_at: str | None = None,
) -> dict[str, Any]:
    norm_tag, version = _normalize_tag_and_version(tag)
    notes = notes_file.read_text(encoding="utf-8").strip() if (notes_file and notes_file.is_file()) else ""
    installers = _discover_installers(artifacts_dir)
    if not installers:
        raise RuntimeError(f"No recognized installer artifacts found under {artifacts_dir}")

    assets: dict[str, dict[str, Any]] = {}
    for asset_name, file_path in installers:
        platform_key = ASSET_PLATFORM_MAP[asset_name]
        digest, size = _sha256_and_size(file_path)
        assets[platform_key] = {
            "name": asset_name,
            "size": size,
            "sha256": digest,
            "urls": [
                f"https://cnb.cool/{cnb_repo}/-/releases/download/{norm_tag}/{asset_name}",
                f"https://github.com/{github_repo}/releases/download/{norm_tag}/{asset_name}",
            ],
        }

    manifest = {
        "version": version,
        "tag": norm_tag,
        "published_at": published_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "notes": notes,
        "release_urls": {
            "cnb": f"https://cnb.cool/{cnb_repo}/-/releases/tag/{norm_tag}",
            "github": f"https://github.com/{github_repo}/releases/tag/{norm_tag}",
        },
        "assets": assets,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def _collect_upload_files(artifacts_dir: Path) -> list[Path]:
    installers = [p for _name, p in _discover_installers(artifacts_dir)]
    manifests = sorted(p for p in artifacts_dir.rglob("latest.json") if p.is_file())
    # Upload installers first, then publish latest.json last so clients never see a broken pointer.
    return installers + manifests[:1]


def publish_cnb_release(
    *,
    tag: str,
    name: str | None,
    notes_file: Path | None,
    artifacts_dir: Path,
    cnb_repo: str = DEFAULT_CNB_REPO,
    api_base: str = DEFAULT_CNB_API_BASE,
    timeout: int = 300,
) -> dict[str, Any]:
    token = os.environ.get("CNB_TOKEN", "").strip()
    if not token:
        raise RuntimeError("CNB_TOKEN environment variable is required for --publish-cnb")

    norm_tag, _version = _normalize_tag_and_version(tag)
    release_name = (name or norm_tag).strip()
    body = notes_file.read_text(encoding="utf-8").strip() if (notes_file and notes_file.is_file()) else ""
    api_base_norm = api_base.rstrip("/")
    auth_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }

    # 1. Idempotently get or create release
    tag_url = f"{api_base_norm}/{cnb_repo}/-/releases/tags/{norm_tag}"
    get_resp = requests.get(tag_url, headers=auth_headers, timeout=30)
    if get_resp.status_code == 200:
        release = get_resp.json()
        release_id = release["id"]
        patch_url = f"{api_base_norm}/{cnb_repo}/-/releases/{release_id}"
        patch_resp = requests.patch(
            patch_url,
            headers={**auth_headers, "Content-Type": "application/json"},
            json={
                "name": release_name,
                "body": body,
                "make_latest": "true",
            },
            timeout=30,
        )
        patch_resp.raise_for_status()
        if patch_resp.content and patch_resp.content.strip():
            release = patch_resp.json() or release
    elif get_resp.status_code == 404:
        create_url = f"{api_base_norm}/{cnb_repo}/-/releases"
        create_resp = requests.post(
            create_url,
            headers={**auth_headers, "Content-Type": "application/json"},
            json={
                "tag_name": norm_tag,
                "name": release_name,
                "body": body,
                "make_latest": "true",
                "draft": False,
                "prerelease": False,
            },
            timeout=30,
        )
        create_resp.raise_for_status()
        release = create_resp.json()
        release_id = release["id"]
    else:
        raise RuntimeError(f"CNB release lookup failed ({get_resp.status_code})")

    files = _collect_upload_files(artifacts_dir)
    if not files:
        raise RuntimeError(f"No release files found under {artifacts_dir}")

    uploaded: list[str] = []
    for file_path in files:
        size = file_path.stat().st_size
        init_url = f"{api_base_norm}/{cnb_repo}/-/releases/{release_id}/asset-upload-url"
        init_resp = requests.post(
            init_url,
            headers={**auth_headers, "Content-Type": "application/json"},
            json={
                "asset_name": file_path.name,
                "size": size,
                "overwrite": True,
            },
            timeout=30,
        )
        init_resp.raise_for_status()
        ticket = init_resp.json()
        upload_url = ticket["upload_url"]
        verify_url = _validate_cnb_verify_url(str(ticket["verify_url"]), api_base_norm)

        # CRITICAL: Never forward the CNB Bearer token to the object-storage upload_url.
        with open(file_path, "rb") as fp:
            put_resp = requests.put(
                upload_url,
                data=fp,
                headers={"Content-Length": str(size)},
                timeout=timeout,
            )
        put_resp.raise_for_status()

        verify_resp = requests.post(
            verify_url,
            headers=auth_headers,
            data=b"",
            timeout=30,
        )
        verify_resp.raise_for_status()
        uploaded.append(file_path.name)
        print(f"[cnb-release] uploaded {file_path.name} ({size} bytes)")

    return {"release_id": release_id, "tag": norm_tag, "uploaded": uploaded}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--extract-notes", action="store_true", help="Extract current tag section from RELEASE_NOTES.md")
    mode.add_argument("--generate-manifest", action="store_true", help="Generate latest.json with SHA-256 & sizes")
    mode.add_argument("--publish-cnb", action="store_true", help="Publish release & artifacts to CNB Releases")

    parser.add_argument("--tag", required=True, help="Release tag (e.g. v1.0.5)")
    parser.add_argument("--name", default=None, help="Release display title (defaults to --tag)")
    parser.add_argument("--notes-file", type=Path, default=None, help="Path to markdown release notes file")
    parser.add_argument("--artifacts-dir", type=Path, default=None, help="Directory containing built installers")
    parser.add_argument("--cnb-repo", default=DEFAULT_CNB_REPO, help="CNB repo slug (owner/repo)")
    parser.add_argument("--github-repo", default=DEFAULT_GITHUB_REPO, help="GitHub repo slug (owner/repo)")
    parser.add_argument("--api-base", default=DEFAULT_CNB_API_BASE, help="CNB API base URL")
    parser.add_argument("--output", type=Path, default=None, help="Output file path")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.extract_notes:
        if not args.notes_file or not args.output:
            parser.error("--extract-notes requires --notes-file and --output")
        text = args.notes_file.read_text(encoding="utf-8")
        section = extract_tag_release_notes(text, args.tag)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(section + "\n", encoding="utf-8")
        print(f"[notes] extracted notes for {args.tag} -> {args.output}")
        return 0

    if args.generate_manifest:
        if not args.artifacts_dir or not args.output:
            parser.error("--generate-manifest requires --artifacts-dir and --output")
        manifest = generate_manifest(
            tag=args.tag,
            notes_file=args.notes_file,
            artifacts_dir=args.artifacts_dir,
            cnb_repo=args.cnb_repo,
            github_repo=args.github_repo,
            output_path=args.output,
        )
        print(f"[manifest] generated {args.output} for {manifest['tag']} ({len(manifest['assets'])} assets)")
        return 0

    if args.publish_cnb:
        if not args.artifacts_dir:
            parser.error("--publish-cnb requires --artifacts-dir")
        result = publish_cnb_release(
            tag=args.tag,
            name=args.name,
            notes_file=args.notes_file,
            artifacts_dir=args.artifacts_dir,
            cnb_repo=args.cnb_repo,
            api_base=args.api_base,
        )
        print(f"[cnb-release] published {result['tag']} with {len(result['uploaded'])} files")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
