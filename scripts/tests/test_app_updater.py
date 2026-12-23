# -*- coding: utf-8 -*-
"""Tests for version resolution, security-hardened auto-updater, API endpoints, and CNB publisher."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import threading
import urllib.error
import urllib.request

from fastapi.testclient import TestClient
import pytest

from scripts.tools import publish_cnb_release
from web.backend import config as backend_config
from web.backend.main import app
from web.backend.services import app_updater
from web.backend.version import (
    get_app_version,
    is_desktop_mode,
    is_newer_version,
    parse_semver,
)


@pytest.fixture(autouse=True)
def _reset_updater():
    app_updater.reset_state_for_tests()
    yield
    app_updater.reset_state_for_tests()


class _FakeHeaders:
    def __init__(self, values: dict[str, str] | None = None):
        self._values = {k.lower(): v for k, v in (values or {}).items()}

    def get(self, key: str, default=None):
        return self._values.get(key.lower(), default)


class _FakeHTTPResponse:
    def __init__(self, data: bytes, headers: dict[str, str] | None = None, status: int = 200):
        self._buf = io.BytesIO(data)
        self.headers = _FakeHeaders(headers)
        self.status = status

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeOpener:
    def __init__(self, handler):
        self._handler = handler

    def open(self, req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        return self._handler(url, req, timeout)


def _sample_manifest(
    version: str = "1.0.5",
    *,
    sha256: str = "a" * 64,
    size: int = 12345,
    asset_name: str = "InvestPro-Setup-Windows-x64.exe",
    platform_key: str = "win64",
    urls: list[str] | None = None,
) -> dict:
    return {
        "version": version,
        "tag": f"v{version}",
        "published_at": "2026-12-23T04:00:00Z",
        "notes": "Release notes line 1\n<script>alert(1)</script>",
        "release_urls": {
            "cnb": f"https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases/tag/v{version}",
            "github": f"https://github.com/lierwang19/MyInvestmentSystem/releases/tag/v{version}",
        },
        "assets": {
            platform_key: {
                "name": asset_name,
                "size": size,
                "sha256": sha256,
                "urls": urls
                or [
                    f"https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases/download/v{version}/{asset_name}",
                    f"https://github.com/lierwang19/MyInvestmentSystem/releases/download/v{version}/{asset_name}",
                ],
            }
        },
    }


def test_parse_semver_and_is_newer_version():
    assert parse_semver("1.0.4") == (1, 0, 4, 1, ())
    assert parse_semver("v1.0.5") == (1, 0, 5, 1, ())
    assert parse_semver("V2.1.0+build.123") == (2, 1, 0, 1, ())
    assert parse_semver("1.0.5-rc1") < parse_semver("1.0.5")
    assert parse_semver("1.0.5-rc.2") < parse_semver("1.0.5-rc.10") < parse_semver("1.0.5")
    assert parse_semver("1.0.5+meta1") == parse_semver("1.0.5+meta2")

    for bad in ("", "vv1.0.0", "1.0", "1.0.0.1", "01.0.0", "abc", "1.0.0-", "1.0.0+", "1.0.0-bad space"):
        assert parse_semver(bad) is None, f"Expected None for malformed version {bad!r}"

    assert is_newer_version("1.0.5", "1.0.4") is True
    assert is_newer_version("v1.1.0", "1.0.9") is True
    assert is_newer_version("1.0.5-rc1", "1.0.5") is False
    assert is_newer_version("1.0.5", "1.0.5-rc1") is True
    assert is_newer_version("1.0.4", "1.0.4") is False
    assert is_newer_version("1.0.3", "1.0.4") is False
    assert is_newer_version("bad", "1.0.4") is False
    assert is_newer_version("1.0.5", "bad") is False


def test_get_app_version_prefers_env_then_file(monkeypatch):
    monkeypatch.setenv("MIS_APP_VERSION", "v9.9.9")
    assert get_app_version() == "9.9.9"
    monkeypatch.delenv("MIS_APP_VERSION", raising=False)
    assert get_app_version() == "1.0.5"


@pytest.mark.parametrize(
    "url",
    [
        "http://cnb.cool/ds_investpro/myinvestmentsystem/-/releases/latest/download/latest.json",
        "https://user:pass@github.com/a/b/c.exe",
        "https://github.com@evil.com/c.exe",
        "https://127.0.0.1/c.exe",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.1/c.exe",
        "https://[::1]/c.exe",
        "https://evil.com/InvestPro.exe",
        "https://github.com.evil.com/InvestPro.exe",
        "https://api.github.com/repos/lierwang19/MyInvestmentSystem/releases/latest",
        "https://cnb.cool:8443/a.exe",
        "https://cnb.cool/a.exe\r\nX-Injected: 1",
    ],
)
def test_validate_download_url_rejects_unsafe(url):
    with pytest.raises(ValueError):
        app_updater._validate_download_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases/latest/download/latest.json",
        "https://cos.cnb.cool/bucket/InvestPro-Setup-Windows-x64.exe",
        "https://asset.cnb.cool/path/InvestPro-macOS-arm64.dmg",
        "https://foo.myqcloud.com/release/InvestPro-Setup-Windows-x64.exe",
        "https://github.com/lierwang19/MyInvestmentSystem/releases/download/v1.0.5/InvestPro-Setup-Windows-x64.exe",
        "https://objects.githubusercontent.com/github-production-release-asset/123",
        "https://release-assets.githubusercontent.com/github-production-release-asset/456",
    ],
)
def test_validate_download_url_allows_trusted_hosts(url):
    assert app_updater._validate_download_url(url) == url


def test_safe_redirect_handler_blocks_evil_hop_and_excess_redirects():
    handler = app_updater._SafeRedirectHandler(max_redirects=5)
    req = urllib.request.Request(app_updater.CNB_MANIFEST_URL)
    with pytest.raises(ValueError, match="allowlist"):
        handler.redirect_request(req, None, 302, "Found", {}, "https://evil.com/payload.exe")

    handler2 = app_updater._SafeRedirectHandler(max_redirects=5)
    for idx in range(5):
        out = handler2.redirect_request(
            req,
            None,
            302,
            "Found",
            {},
            f"https://cos.cnb.cool/hop-{idx}.exe",
        )
        assert out is not None
    with pytest.raises(ValueError, match="Too many redirects"):
        handler2.redirect_request(req, None, 302, "Found", {}, "https://cos.cnb.cool/hop-final.exe")


@pytest.mark.parametrize(
    "name,platform_key",
    [
        ("../InvestPro.exe", "win64"),
        ("sub/InvestPro.exe", "win64"),
        ("sub\\InvestPro.exe", "win64"),
        ("C:InvestPro.exe", "win64"),
        (".hidden.exe", "win64"),
        ("InvestPro.dmg", "win64"),
        ("InvestPro.exe", "mac_arm64"),
        ("InvestPro setup.exe", "win64"),
        ("InvestPro.exe", "linux"),
    ],
)
def test_validate_asset_filename_rejects_invalid(name, platform_key):
    with pytest.raises(ValueError):
        app_updater._validate_asset_filename(name, platform_key)


def test_validate_asset_filename_allows_valid():
    assert app_updater._validate_asset_filename("InvestPro-Setup-Windows-x64.exe", "win64") == "InvestPro-Setup-Windows-x64.exe"
    assert app_updater._validate_asset_filename("InvestPro-macOS-arm64.dmg", "mac_arm64") == "InvestPro-macOS-arm64.dmg"
    assert app_updater._validate_asset_filename("InvestPro-macOS-x64.dmg", "mac_x64") == "InvestPro-macOS-x64.dmg"


def test_check_for_updates_cnb_primary_and_ttl_cache(monkeypatch):
    monkeypatch.setenv("MIS_APP_VERSION", "1.0.4")
    monkeypatch.setenv("MIS_DESKTOP_MODE", "1")
    monkeypatch.setattr(app_updater, "get_platform_key", lambda: "win64")

    calls: list[str] = []

    def fake_open(url, _req, _timeout):
        calls.append(url)
        if url == app_updater.CNB_MANIFEST_URL:
            return _FakeHTTPResponse(json.dumps(_sample_manifest("1.0.5")).encode("utf-8"))
        raise AssertionError(f"Unexpected URL called: {url}")

    monkeypatch.setattr(app_updater, "_build_safe_opener", lambda validator=None: _FakeOpener(fake_open))

    res1 = app_updater.check_for_updates(force=False)
    assert res1["source"] == "cnb"
    assert res1["source_label"] == "CNB 国内高速"
    assert res1["has_update"] is True
    assert res1["can_auto_upgrade"] is True
    assert res1["latest_version"] == "1.0.5"
    assert len(calls) == 1

    # Cached within TTL
    res2 = app_updater.check_for_updates(force=False)
    assert res2["latest_version"] == "1.0.5"
    assert len(calls) == 1

    # Bypass cache on force=True
    res3 = app_updater.check_for_updates(force=True)
    assert res3["latest_version"] == "1.0.5"
    assert len(calls) == 2


def test_check_for_updates_github_manifest_fallback(monkeypatch):
    monkeypatch.setenv("MIS_APP_VERSION", "1.0.4")
    monkeypatch.setenv("MIS_DESKTOP_MODE", "1")
    monkeypatch.setattr(app_updater, "get_platform_key", lambda: "win64")

    calls: list[str] = []

    def fake_open(url, _req, _timeout):
        calls.append(url)
        if url == app_updater.CNB_MANIFEST_URL:
            raise urllib.error.URLError("cnb down")
        if url == app_updater.GITHUB_MANIFEST_URL:
            return _FakeHTTPResponse(json.dumps(_sample_manifest("1.0.6")).encode("utf-8"))
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(app_updater, "_build_safe_opener", lambda validator=None: _FakeOpener(fake_open))

    res = app_updater.check_for_updates(force=True)
    assert calls == [app_updater.CNB_MANIFEST_URL, app_updater.GITHUB_MANIFEST_URL]
    assert res["source"] == "github"
    assert res["source_label"] == "GitHub Releases"
    assert res["latest_version"] == "1.0.6"
    assert res["can_auto_upgrade"] is True


def test_check_for_updates_github_api_metadata_only_fallback(monkeypatch):
    monkeypatch.setenv("MIS_APP_VERSION", "1.0.4")
    monkeypatch.setenv("MIS_DESKTOP_MODE", "1")
    monkeypatch.setattr(app_updater, "get_platform_key", lambda: "win64")

    def fake_open(url, _req, _timeout):
        if url in (app_updater.CNB_MANIFEST_URL, app_updater.GITHUB_MANIFEST_URL):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if url == app_updater.GITHUB_API_LATEST_URL:
            payload = {
                "tag_name": "v1.0.7",
                "body": "Metadata only release",
                "published_at": "2026-12-23T05:00:00Z",
                "html_url": "https://github.com/lierwang19/MyInvestmentSystem/releases/tag/v1.0.7",
            }
            return _FakeHTTPResponse(json.dumps(payload).encode("utf-8"))
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(app_updater, "_build_safe_opener", lambda validator=None: _FakeOpener(fake_open))

    res = app_updater.check_for_updates(force=True)
    assert res["source"] == "github_api"
    assert res["has_update"] is True
    assert res["can_auto_upgrade"] is False
    assert res["latest_version"] == "1.0.7"
    assert res["asset_sha256"] is None


def test_download_sha256_mismatch_deletes_part(monkeypatch, tmp_path):
    monkeypatch.setattr(backend_config, "PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(app_updater, "get_platform_key", lambda: "win64")
    monkeypatch.setattr(app_updater, "_SHUTDOWN_DELAY_SECONDS", 0.0)

    payload = b"corrupted-installer-bytes"
    wrong_sha = "b" * 64

    def fake_open(url, _req, _timeout):
        return _FakeHTTPResponse(payload, headers={"Content-Length": str(len(payload))})

    monkeypatch.setattr(app_updater, "_build_safe_opener", lambda validator=None: _FakeOpener(fake_open))

    asset = {
        "name": "InvestPro-Setup-Windows-x64.exe",
        "size": len(payload),
        "sha256": wrong_sha,
        "platform": "win64",
        "version": "1.0.5",
        "urls": [
            ("https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases/download/v1.0.5/InvestPro-Setup-Windows-x64.exe", "cnb", "CNB 国内高速"),
        ],
    }
    app_updater._download_and_install_worker(asset, None)

    updates_dir = tmp_path / "data" / "updates"
    assert not (updates_dir / "InvestPro-Setup-Windows-x64.exe.part").exists()
    assert not (updates_dir / "InvestPro-Setup-Windows-x64.exe").exists()
    status = app_updater.get_update_status()
    assert status["state"] == "error"
    assert "SHA-256" in (status["error"] or "")


def test_download_sha256_match_atomic_replace_and_windows_spawn(monkeypatch, tmp_path):
    monkeypatch.setattr(backend_config, "PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(app_updater, "get_platform_key", lambda: "win64")
    monkeypatch.setattr(app_updater, "_SHUTDOWN_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(sys, "platform", "win32")

    payload = b"valid-installer-content-123456"
    expected_sha = hashlib.sha256(payload).hexdigest()

    def fake_open(url, _req, _timeout):
        return _FakeHTTPResponse(payload, headers={"Content-Length": str(len(payload))})

    monkeypatch.setattr(app_updater, "_build_safe_opener", lambda validator=None: _FakeOpener(fake_open))

    popen_calls: list[tuple[list[str], dict]] = []

    def fake_popen(cmd, **kwargs):
        popen_calls.append((cmd, kwargs))
        return object()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    shutdown_called = threading.Event()

    asset = {
        "name": "InvestPro-Setup-Windows-x64.exe",
        "size": len(payload),
        "sha256": expected_sha,
        "platform": "win64",
        "version": "1.0.5",
        "urls": [
            ("https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases/download/v1.0.5/InvestPro-Setup-Windows-x64.exe", "cnb", "CNB 国内高速"),
        ],
    }
    app_updater._download_and_install_worker(asset, shutdown_called.set)

    final_path = tmp_path / "data" / "updates" / "InvestPro-Setup-Windows-x64.exe"
    part_path = tmp_path / "data" / "updates" / "InvestPro-Setup-Windows-x64.exe.part"
    assert final_path.is_file()
    assert final_path.read_bytes() == payload
    assert not part_path.exists()

    assert len(popen_calls) == 1
    cmd, kwargs = popen_calls[0]
    assert cmd[0] == str(final_path.resolve())
    assert "/SP-" in cmd
    assert "/SILENT" in cmd
    assert "/AUTOUPGRADE" in cmd
    assert any(arg.startswith("/DIR=") for arg in cmd)
    assert kwargs["shell"] is False
    assert kwargs["close_fds"] is True
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert kwargs["stderr"] is subprocess.DEVNULL
    expected_flags = (
        app_updater.DETACHED_PROCESS
        | app_updater.CREATE_NEW_PROCESS_GROUP
        | app_updater.CREATE_BREAKAWAY_FROM_JOB
    )
    assert kwargs["creationflags"] == expected_flags
    assert shutdown_called.is_set()
    assert app_updater.get_update_status()["state"] == "installing"


def test_api_version_fields_and_install_guards(monkeypatch):
    monkeypatch.setenv("MIS_APP_VERSION", "1.0.4")
    monkeypatch.delenv("MIS_DESKTOP_MODE", raising=False)
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("ALLOW_UNAUTHENTICATED_PRIVILEGED_OPS", raising=False)

    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["version"] == "1.0.4"
    assert health.json()["desktop_mode"] is False

    status = client.get("/api/system/status")
    assert status.status_code == 200
    assert status.json()["app_version"] == "1.0.4"
    assert status.json()["desktop_mode"] is False
    assert "platform" in status.json()

    # No ADMIN_TOKEN and unauth disallowed -> 503
    r503 = client.post("/api/system/update/install")
    assert r503.status_code == 503

    # Wrong ADMIN_TOKEN -> 401
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-secret")
    r401 = client.post("/api/system/update/install", headers={"X-Admin-Token": "wrong"})
    assert r401.status_code == 401

    # Correct ADMIN_TOKEN but non-desktop mode -> 403
    r403 = client.post("/api/system/update/install", headers={"X-Admin-Token": "test-admin-secret"})
    assert r403.status_code == 403


def test_publish_cnb_release_extract_notes_and_manifest(tmp_path):
    notes_md = (
        "# InvestPro v1.0.5\n\n"
        "---\n\n"
        "## v1.0.5 更新内容（2026-12-23）\n\n"
        "- Auto-updater feature\n\n"
        "---\n\n"
        "## v1.0.4 更新内容（2026-12-18）\n\n"
        "- Older feature\n"
    )
    extracted = publish_cnb_release.extract_tag_release_notes(notes_md, "v1.0.5")
    assert "Auto-updater feature" in extracted
    assert "Older feature" not in extracted

    art_dir = tmp_path / "artifacts"
    win_file = art_dir / "InvestPro-Setup-Windows-x64" / "InvestPro-Setup-Windows-x64.exe"
    mac_file = art_dir / "InvestPro-macOS-arm64" / "InvestPro-macOS-arm64.dmg"
    win_file.parent.mkdir(parents=True)
    mac_file.parent.mkdir(parents=True)
    win_bytes = b"win-binary-data"
    mac_bytes = b"mac-binary-data"
    win_file.write_bytes(win_bytes)
    mac_file.write_bytes(mac_bytes)

    notes_file = tmp_path / "release_body.md"
    notes_file.write_text(extracted, encoding="utf-8")
    out_manifest = art_dir / "latest.json"

    manifest = publish_cnb_release.generate_manifest(
        tag="v1.0.5",
        notes_file=notes_file,
        artifacts_dir=art_dir,
        output_path=out_manifest,
        published_at="2026-12-23T04:00:00Z",
    )
    assert manifest["version"] == "1.0.5"
    assert manifest["tag"] == "v1.0.5"
    assert manifest["assets"]["win64"]["size"] == len(win_bytes)
    assert manifest["assets"]["win64"]["sha256"] == hashlib.sha256(win_bytes).hexdigest()
    assert manifest["assets"]["win64"]["urls"][0].startswith("https://cnb.cool/")
    assert manifest["assets"]["win64"]["urls"][1].startswith("https://github.com/")
    assert manifest["assets"]["mac_arm64"]["size"] == len(mac_bytes)
    assert manifest["assets"]["mac_arm64"]["sha256"] == hashlib.sha256(mac_bytes).hexdigest()


def test_publish_cnb_release_three_step_upload_strips_auth_on_put(monkeypatch, tmp_path):
    monkeypatch.setenv("CNB_TOKEN", "test-cnb-token")

    art_dir = tmp_path / "artifacts"
    art_dir.mkdir()
    exe = art_dir / "InvestPro-Setup-Windows-x64.exe"
    exe.write_bytes(b"exe-bytes")
    manifest = art_dir / "latest.json"
    manifest.write_text('{"version":"1.0.5"}', encoding="utf-8")

    events: list[tuple[str, str, dict]] = []

    class _Resp:
        def __init__(self, status_code: int, payload=None):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    def fake_get(url, headers=None, timeout=None):
        events.append(("GET", url, dict(headers or {})))
        return _Resp(404)

    def fake_post(url, headers=None, json=None, data=None, timeout=None):
        events.append(("POST", url, dict(headers or {})))
        if url.endswith("/-/releases"):
            return _Resp(201, {"id": "rel-42"})
        if url.endswith("/asset-upload-url"):
            return _Resp(
                200,
                {
                    "upload_url": f"https://cos.example.invalid/upload/{json['asset_name']}",
                    "verify_url": f"/ds_investpro/myinvestmentsystem/-/releases/rel-42/asset-upload-complete/{json['asset_name']}",
                },
            )
        return _Resp(200, {})

    def fake_put(url, data=None, headers=None, timeout=None):
        events.append(("PUT", url, dict(headers or {})))
        _ = data.read()
        return _Resp(200)

    monkeypatch.setattr(publish_cnb_release.requests, "get", fake_get)
    monkeypatch.setattr(publish_cnb_release.requests, "post", fake_post)
    monkeypatch.setattr(publish_cnb_release.requests, "put", fake_put)

    result = publish_cnb_release.publish_cnb_release(
        tag="v1.0.5",
        name="InvestPro v1.0.5",
        notes_file=None,
        artifacts_dir=art_dir,
    )
    assert result["uploaded"] == ["InvestPro-Setup-Windows-x64.exe", "latest.json"]

    put_events = [e for e in events if e[0] == "PUT"]
    assert len(put_events) == 2
    for _method, _url, hdrs in put_events:
        assert all(k.lower() != "authorization" for k in hdrs), f"Auth leaked on PUT: {hdrs}"

    api_events = [e for e in events if e[0] in ("GET", "POST")]
    assert len(api_events) == 6  # GET tag + POST create + 2 * (POST ticket + POST verify)
    for _method, url, hdrs in api_events:
        assert url.startswith("https://api.cnb.cool/")
        assert hdrs.get("Authorization") == "Bearer test-cnb-token"


def test_is_desktop_mode_strict_value(monkeypatch):
    monkeypatch.delenv("MIS_DESKTOP_MODE", raising=False)
    assert is_desktop_mode() is False
    for falsy in ("", "0", "true", "TRUE", "yes", "on", "2"):
        monkeypatch.setenv("MIS_DESKTOP_MODE", falsy)
        assert is_desktop_mode() is False, f"Expected False for MIS_DESKTOP_MODE={falsy!r}"
    monkeypatch.setenv("MIS_DESKTOP_MODE", " 1 ")
    assert is_desktop_mode() is True


def test_resolve_safe_update_paths_rejects_symlinks(monkeypatch, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()

    # 1. Symlinked data/updates directory
    root1 = tmp_path / "root1"
    (root1 / "data").mkdir(parents=True)
    (root1 / "data" / "updates").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(backend_config, "PROJECT_ROOT", str(root1))
    with pytest.raises(ValueError, match="symlink|junction"):
        app_updater._resolve_safe_update_paths("InvestPro-Setup-Windows-x64.exe", "win64")

    # 2. Symlinked data directory
    root2 = tmp_path / "root2"
    root2.mkdir()
    (root2 / "data").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(backend_config, "PROJECT_ROOT", str(root2))
    with pytest.raises(ValueError, match="symlink|junction"):
        app_updater._resolve_safe_update_paths("InvestPro-Setup-Windows-x64.exe", "win64")

    # 3. Symlinked .part file
    root3 = tmp_path / "root3"
    updates3 = root3 / "data" / "updates"
    updates3.mkdir(parents=True)
    outside_file = outside / "target.bin"
    outside_file.write_bytes(b"x")
    (updates3 / "InvestPro-Setup-Windows-x64.exe.part").symlink_to(outside_file)
    monkeypatch.setattr(backend_config, "PROJECT_ROOT", str(root3))
    with pytest.raises(ValueError, match="symlink|junction"):
        app_updater._resolve_safe_update_paths("InvestPro-Setup-Windows-x64.exe", "win64")

    # 4. Symlinked final installer file
    root4 = tmp_path / "root4"
    updates4 = root4 / "data" / "updates"
    updates4.mkdir(parents=True)
    (updates4 / "InvestPro-Setup-Windows-x64.exe").symlink_to(outside_file)
    monkeypatch.setattr(backend_config, "PROJECT_ROOT", str(root4))
    with pytest.raises(ValueError, match="symlink|junction"):
        app_updater._resolve_safe_update_paths("InvestPro-Setup-Windows-x64.exe", "win64")


def test_failed_forced_refresh_clears_cached_verified_asset(monkeypatch):
    monkeypatch.setenv("MIS_APP_VERSION", "1.0.4")
    monkeypatch.setenv("MIS_DESKTOP_MODE", "1")
    monkeypatch.setattr(app_updater, "get_platform_key", lambda: "win64")

    def ok_open(url, _req, _timeout):
        if url == app_updater.CNB_MANIFEST_URL:
            return _FakeHTTPResponse(json.dumps(_sample_manifest("1.0.5")).encode("utf-8"))
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(app_updater, "_build_safe_opener", lambda validator=None: _FakeOpener(ok_open))
    res = app_updater.check_for_updates(force=True)
    assert res["can_auto_upgrade"] is True
    assert app_updater._verified_asset is not None

    def fail_open(url, _req, _timeout):
        raise urllib.error.URLError("network down")

    monkeypatch.setattr(app_updater, "_build_safe_opener", lambda validator=None: _FakeOpener(fail_open))
    res_fail = app_updater.check_for_updates(force=True)
    assert res_fail["error"] is not None
    assert res_fail["can_auto_upgrade"] is False
    assert app_updater._verified_asset is None

    with pytest.raises(ValueError):
        app_updater.start_update_install()

    # Expired TTL cache with failing refresh must also block start_update_install()
    monkeypatch.setattr(app_updater, "_build_safe_opener", lambda validator=None: _FakeOpener(ok_open))
    assert app_updater.check_for_updates(force=True)["can_auto_upgrade"] is True
    with app_updater._state_lock:
        app_updater._check_cache_ts -= app_updater.CHECK_CACHE_TTL_SECONDS + 1

    monkeypatch.setattr(app_updater, "_build_safe_opener", lambda validator=None: _FakeOpener(fail_open))
    with pytest.raises(ValueError):
        app_updater.start_update_install()
    assert app_updater._verified_asset is None


@pytest.mark.parametrize(
    "bad_verify_url",
    [
        "http://api.cnb.cool/ds_investpro/myinvestmentsystem/-/releases/rel-1/verify",
        "https://evil.com/verify",
        "//evil.com/verify",
        "https://user:pass@api.cnb.cool/verify",
        "https://api.cnb.cool:8443/verify",
    ],
)
def test_publish_cnb_release_rejects_unsafe_verify_url(monkeypatch, tmp_path, bad_verify_url):
    monkeypatch.setenv("CNB_TOKEN", "test-cnb-token")
    art_dir = tmp_path / "artifacts"
    art_dir.mkdir()
    (art_dir / "InvestPro-Setup-Windows-x64.exe").write_bytes(b"exe-bytes")

    sent_verify_urls: list[str] = []

    class _Resp:
        def __init__(self, status_code: int, payload=None):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    def fake_get(url, headers=None, timeout=None):
        return _Resp(404)

    def fake_post(url, headers=None, json=None, data=None, timeout=None):
        if url.endswith("/-/releases"):
            return _Resp(201, {"id": "rel-42"})
        if url.endswith("/asset-upload-url"):
            return _Resp(
                200,
                {
                    "upload_url": "https://cos.example.invalid/upload/exe",
                    "verify_url": bad_verify_url,
                },
            )
        sent_verify_urls.append(url)
        return _Resp(200, {})

    def fake_put(url, data=None, headers=None, timeout=None):
        raise AssertionError("PUT should not run when verify_url is rejected")

    monkeypatch.setattr(publish_cnb_release.requests, "get", fake_get)
    monkeypatch.setattr(publish_cnb_release.requests, "post", fake_post)
    monkeypatch.setattr(publish_cnb_release.requests, "put", fake_put)

    with pytest.raises(ValueError):
        publish_cnb_release.publish_cnb_release(
            tag="v1.0.5",
            name="InvestPro v1.0.5",
            notes_file=None,
            artifacts_dir=art_dir,
        )
    assert sent_verify_urls == []


def test_extract_tag_release_notes_exact_boundary_and_concise_fallback():
    notes_md = (
        "# Release Notes\n\n"
        "## v1.0.4-rc1 预发布说明\n\n"
        "- RC1 item\n\n"
        "---\n\n"
        "## v1.0.4 正式版\n\n"
        "- Final 1.0.4 item\n\n"
        "---\n\n"
        "## v1.0.3 旧版本\n\n"
        "- Old secret history item\n"
    )
    matched = publish_cnb_release.extract_tag_release_notes(notes_md, "v1.0.4")
    assert "Final 1.0.4 item" in matched
    assert "RC1 item" not in matched
    assert "Old secret history item" not in matched

    missing = publish_cnb_release.extract_tag_release_notes(notes_md, "v9.9.9")
    assert "v9.9.9" in missing
    assert "docs/RELEASE_NOTES.md" in missing
    assert "Old secret history item" not in missing
