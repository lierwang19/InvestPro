# -*- coding: utf-8 -*-
"""Security-hardened dual-source (CNB primary + GitHub fallback) desktop auto-updater."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import ipaddress
import json
import logging
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import ssl
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional
import urllib.error
import urllib.parse
import urllib.request

from web.backend import config as backend_config
from web.backend.version import (
    get_app_version,
    get_platform_key,
    is_desktop_mode,
    is_newer_version,
    parse_semver,
)

logger = logging.getLogger("invest.updater")

# Immutable hardcoded update endpoints (never accept URLs from client requests).
CNB_MANIFEST_URL = "https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases/latest/download/latest.json"
GITHUB_MANIFEST_URL = "https://github.com/lierwang19/MyInvestmentSystem/releases/latest/download/latest.json"
GITHUB_API_LATEST_URL = "https://api.github.com/repos/lierwang19/MyInvestmentSystem/releases/latest"
CNB_RELEASES_PAGE = "https://cnb.cool/ds_investpro/myinvestmentsystem/-/releases"
GITHUB_RELEASES_PAGE = "https://github.com/lierwang19/MyInvestmentSystem/releases"

CHECK_CACHE_TTL_SECONDS = 15 * 60
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_INSTALLER_BYTES = 800 * 1024 * 1024
MAX_REDIRECTS = 5
DOWNLOAD_CHUNK_SIZE = 256 * 1024
REQUEST_TIMEOUT_SECONDS = 10
DOWNLOAD_TIMEOUT_SECONDS = 60
_SHUTDOWN_DELAY_SECONDS = 0.8

# Windows process creation flags (defined numerically so cross-platform tests run on Linux).
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

# Strictly excludes api.github.com from asset/manifest downloads.
_ALLOWED_DOWNLOAD_HOSTS = frozenset({
    "cnb.cool",
    "cos.cnb.cool",
    "asset.cnb.cool",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
})
_ALLOWED_DOWNLOAD_SUFFIXES = (
    ".cnb.cool",
    ".myqcloud.com",
    ".githubusercontent.com",
)
_ALLOWED_RELEASE_PAGE_HOSTS = frozenset({"cnb.cool", "github.com"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SUPPORTED_AUTO_PLATFORMS = frozenset({"win64", "mac_arm64", "mac_x64"})

_PLATFORM_SUFFIXES = {
    "win64": ".exe",
    "mac_arm64": ".dmg",
    "mac_x64": ".dmg",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_install_state() -> dict[str, Any]:
    return {
        "state": "idle",
        "version": None,
        "asset_name": None,
        "active_source": None,
        "active_source_label": None,
        "downloaded_bytes": 0,
        "total_bytes": 0,
        "percent": 0.0,
        "message": "",
        "error": None,
        "installer_path": None,
        "updated_at": None,
    }


_state_lock = threading.Lock()
_check_cache_ts: Optional[float] = None
_check_cache_result: Optional[dict[str, Any]] = None
_verified_asset: Optional[dict[str, Any]] = None
_install_state: dict[str, Any] = _default_install_state()


def reset_state_for_tests() -> None:
    """Clear cached manifest and install state (intended for unit tests)."""
    global _check_cache_ts, _check_cache_result, _verified_asset, _install_state
    with _state_lock:
        _check_cache_ts = None
        _check_cache_result = None
        _verified_asset = None
        _install_state = _default_install_state()


def _source_from_url(url: str) -> tuple[str, str]:
    host = (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
    if host == "cnb.cool" or host.endswith(".cnb.cool") or host.endswith(".myqcloud.com"):
        return ("cnb", "CNB 国内高速")
    return ("github", "GitHub Releases")


def _has_forbidden_chars(url: str) -> bool:
    return any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url)


def _validate_https_host_base(url: str) -> tuple[str, str]:
    if not isinstance(url, str) or not url or _has_forbidden_chars(url):
        raise ValueError("Invalid URL")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Refusing non-HTTPS URL scheme: {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("Refusing URL containing userinfo credentials")
    if parsed.port not in (None, 443):
        raise ValueError(f"Refusing non-443 port: {parsed.port!r}")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or ".." in host:
        raise ValueError("Refusing URL without valid hostname")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError(f"Refusing IP literal host: {host!r}")
    return url, host


def _validate_download_url(url: str) -> str:
    """Strictly validate an HTTPS manifest/installer download URL against the allowlist."""
    cleaned, host = _validate_https_host_base(url)
    if host in _ALLOWED_DOWNLOAD_HOSTS:
        return cleaned
    if any(host.endswith(suffix) and len(host) > len(suffix) for suffix in _ALLOWED_DOWNLOAD_SUFFIXES):
        return cleaned
    raise ValueError(f"Refusing download host outside allowlist: {host!r}")


def _validate_metadata_url(url: str) -> str:
    """Allow only the hardcoded GitHub releases metadata endpoint (or download hosts on redirect)."""
    if url == GITHUB_API_LATEST_URL:
        return url
    cleaned, host = _validate_https_host_base(url)
    if host == "api.github.com":
        return cleaned
    return _validate_download_url(cleaned)


def _validate_release_page_url(url: Any, fallback: str) -> str:
    if not isinstance(url, str) or not url:
        return fallback
    try:
        cleaned, host = _validate_https_host_base(url)
    except ValueError:
        return fallback
    if host in _ALLOWED_RELEASE_PAGE_HOSTS:
        return cleaned
    return fallback


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every HTTP redirect hop against the URL allowlist and cap hop count."""

    def __init__(
        self,
        max_redirects: int = MAX_REDIRECTS,
        validator: Callable[[str], str] = _validate_download_url,
    ) -> None:
        super().__init__()
        self._max_redirects = max_redirects
        self._validator = validator
        self._redirect_count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._redirect_count += 1
        if self._redirect_count > self._max_redirects:
            raise ValueError(f"Too many redirects (>{self._max_redirects})")
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        self._validator(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _build_ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _build_safe_opener(validator: Callable[[str], str] = _validate_download_url) -> urllib.request.OpenerDirector:
    ctx = _build_ssl_context()
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx),
        _SafeRedirectHandler(MAX_REDIRECTS, validator),
    )


def _validate_asset_filename(name: str, platform_key: str) -> str:
    """Validate installer basename against path traversal, control chars, and extension mismatch."""
    expected_ext = _PLATFORM_SUFFIXES.get(platform_key)
    if not expected_ext:
        raise ValueError(f"Auto-upgrade unsupported on platform: {platform_key!r}")
    if not isinstance(name, str) or not name:
        raise ValueError("Missing asset filename")
    if name.startswith(".") or ".." in name or "/" in name or "\\" in name or ":" in name:
        raise ValueError(f"Unsafe asset filename: {name!r}")
    if (
        os.path.basename(name) != name
        or PurePosixPath(name).name != name
        or PureWindowsPath(name).name != name
    ):
        raise ValueError(f"Asset filename must be a pure basename: {name!r}")
    if not _SAFE_FILENAME_RE.fullmatch(name):
        raise ValueError(f"Asset filename contains disallowed characters: {name!r}")
    if not name.lower().endswith(expected_ext):
        raise ValueError(f"Asset filename {name!r} does not end with {expected_ext}")
    return name


def _fetch_json(url: str, *, allow_github_api: bool = False, timeout: int = REQUEST_TIMEOUT_SECONDS) -> dict[str, Any]:
    validator = _validate_metadata_url if allow_github_api else _validate_download_url
    validated = validator(url)
    opener = _build_safe_opener(validator=validator)
    req = urllib.request.Request(
        validated,
        headers={
            "User-Agent": f"InvestPro-Updater/{get_app_version()}",
            "Accept": "application/json",
        },
        method="GET",
    )
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError("Update manifest exceeds maximum allowed size")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Update manifest must be a JSON object")
    return data


def _parse_manifest_asset(
    manifest: dict[str, Any],
    platform_key: str,
) -> Optional[dict[str, Any]]:
    assets = manifest.get("assets")
    if not isinstance(assets, dict):
        return None
    entry = assets.get(platform_key)
    if not isinstance(entry, dict):
        return None
    try:
        safe_name = _validate_asset_filename(str(entry.get("name", "")), platform_key)
    except ValueError:
        return None

    raw_sha = entry.get("sha256")
    if not isinstance(raw_sha, str):
        return None
    sha256 = raw_sha.strip().lower()
    if not _SHA256_RE.fullmatch(sha256):
        return None

    raw_size = entry.get("size")
    size: Optional[int] = None
    if raw_size is not None:
        if isinstance(raw_size, bool) or not isinstance(raw_size, int):
            return None
        if raw_size <= 0 or raw_size > MAX_INSTALLER_BYTES:
            return None
        size = raw_size

    raw_urls = entry.get("urls")
    if not isinstance(raw_urls, list):
        return None

    valid_urls: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for candidate in raw_urls:
        if not isinstance(candidate, str) or candidate in seen:
            continue
        try:
            checked = _validate_download_url(candidate)
        except ValueError:
            logger.warning("Skipping disallowed asset URL in manifest: %r", candidate)
            continue
        seen.add(checked)
        src_key, src_label = _source_from_url(checked)
        valid_urls.append((checked, src_key, src_label))

    if not valid_urls:
        return None

    # Always prefer CNB domestic source first, GitHub fallback second.
    valid_urls.sort(key=lambda item: 0 if item[1] == "cnb" else 1)

    return {
        "name": safe_name,
        "sha256": sha256,
        "size": size,
        "urls": valid_urls,
    }


def _parse_manifest_payload(
    manifest: dict[str, Any],
    source: str,
    source_label: str,
    current_version: str,
    desktop_mode: bool,
    platform_key: str,
    checked_at: str,
) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    raw_version = str(manifest.get("version") or manifest.get("tag") or "").strip()
    if parse_semver(raw_version) is None:
        raise ValueError(f"Manifest contains invalid semver: {raw_version!r}")
    latest_version = raw_version[1:] if raw_version[:1] in ("v", "V") else raw_version

    release_urls = manifest.get("release_urls")
    default_page = CNB_RELEASES_PAGE if source == "cnb" else GITHUB_RELEASES_PAGE
    candidate_page: Any = None
    if isinstance(release_urls, dict):
        candidate_page = release_urls.get(source) or release_urls.get("cnb") or release_urls.get("github")
    release_url = _validate_release_page_url(candidate_page, default_page)

    notes = manifest.get("notes")
    notes_str = notes if isinstance(notes, str) else ""
    published_at = manifest.get("published_at")
    published_str = published_at if isinstance(published_at, str) else None

    asset = _parse_manifest_asset(manifest, platform_key)
    has_update = is_newer_version(latest_version, current_version)
    verified_asset_ready = asset is not None
    can_auto_upgrade = bool(
        has_update
        and desktop_mode
        and platform_key in _SUPPORTED_AUTO_PLATFORMS
        and verified_asset_ready
    )

    result = {
        "current_version": current_version,
        "latest_version": latest_version,
        "has_update": has_update,
        "can_auto_upgrade": can_auto_upgrade,
        "desktop_mode": desktop_mode,
        "platform": platform_key,
        "source": source,
        "source_label": source_label,
        "published_at": published_str,
        "notes": notes_str,
        "release_url": release_url,
        "asset_name": asset["name"] if asset else None,
        "asset_size": asset["size"] if asset else None,
        "asset_sha256": asset["sha256"] if asset else None,
        "checked_at": checked_at,
        "error": None,
        "fallback_url": CNB_RELEASES_PAGE if source == "cnb" else GITHUB_RELEASES_PAGE,
    }
    stored_asset = None
    if can_auto_upgrade and asset is not None:
        stored_asset = {
            **asset,
            "version": latest_version,
            "platform": platform_key,
            "checked_at_mono": time.monotonic(),
        }
    return result, stored_asset


def check_for_updates(force: bool = False) -> dict[str, Any]:
    """Check CNB primary manifest, GitHub fallback manifest, then GitHub API metadata."""
    global _check_cache_ts, _check_cache_result, _verified_asset

    current_version = get_app_version()
    desktop_mode = is_desktop_mode()
    platform_key = get_platform_key()
    now_mono = time.monotonic()

    if not force:
        with _state_lock:
            if (
                _check_cache_result is not None
                and _check_cache_ts is not None
                and (now_mono - _check_cache_ts) < CHECK_CACHE_TTL_SECONDS
                and _check_cache_result.get("current_version") == current_version
                and _check_cache_result.get("desktop_mode") == desktop_mode
                and _check_cache_result.get("platform") == platform_key
            ):
                return dict(_check_cache_result)

    checked_at = _utc_now_iso()
    errors: list[str] = []

    manifest_sources = (
        (CNB_MANIFEST_URL, "cnb", "CNB 国内高速"),
        (GITHUB_MANIFEST_URL, "github", "GitHub Releases"),
    )
    for manifest_url, source_key, source_label in manifest_sources:
        try:
            payload = _fetch_json(manifest_url, allow_github_api=False)
            result, stored_asset = _parse_manifest_payload(
                payload,
                source_key,
                source_label,
                current_version,
                desktop_mode,
                platform_key,
                checked_at,
            )
            with _state_lock:
                _check_cache_ts = time.monotonic()
                _check_cache_result = dict(result)
                _verified_asset = stored_asset
            return dict(result)
        except Exception as exc:
            errors.append(f"{source_key}: {exc}")
            logger.warning("Update manifest check failed for %s: %s", source_key, exc)

    # Metadata-only fallback when neither latest.json is available yet (no sha256 -> no auto-upgrade).
    try:
        meta = _fetch_json(GITHUB_API_LATEST_URL, allow_github_api=True)
        raw_tag = str(meta.get("tag_name") or "").strip()
        if parse_semver(raw_tag) is None:
            raise ValueError(f"GitHub release tag_name is not valid semver: {raw_tag!r}")
        latest_version = raw_tag[1:] if raw_tag[:1] in ("v", "V") else raw_tag
        notes = meta.get("body") if isinstance(meta.get("body"), str) else ""
        published_at = meta.get("published_at") if isinstance(meta.get("published_at"), str) else None
        release_url = _validate_release_page_url(meta.get("html_url"), GITHUB_RELEASES_PAGE)
        has_update = is_newer_version(latest_version, current_version)
        result = {
            "current_version": current_version,
            "latest_version": latest_version,
            "has_update": has_update,
            "can_auto_upgrade": False,
            "desktop_mode": desktop_mode,
            "platform": platform_key,
            "source": "github_api",
            "source_label": "GitHub Releases",
            "published_at": published_at,
            "notes": notes,
            "release_url": release_url,
            "asset_name": None,
            "asset_size": None,
            "asset_sha256": None,
            "checked_at": checked_at,
            "error": None,
            "fallback_url": GITHUB_RELEASES_PAGE,
        }
        with _state_lock:
            _check_cache_ts = time.monotonic()
            _check_cache_result = dict(result)
            _verified_asset = None
        return dict(result)
    except Exception as exc:
        errors.append(f"github_api: {exc}")
        logger.warning("GitHub API metadata fallback failed: %s", exc)

    with _state_lock:
        _check_cache_ts = None
        _check_cache_result = None
        _verified_asset = None

    return {
        "current_version": current_version,
        "latest_version": None,
        "has_update": False,
        "can_auto_upgrade": False,
        "desktop_mode": desktop_mode,
        "platform": platform_key,
        "source": None,
        "source_label": None,
        "published_at": None,
        "notes": "",
        "release_url": CNB_RELEASES_PAGE,
        "asset_name": None,
        "asset_size": None,
        "asset_sha256": None,
        "checked_at": checked_at,
        "error": "无法连接更新服务器（CNB 与 GitHub 均不可达）",
        "fallback_url": CNB_RELEASES_PAGE,
    }


def get_update_status() -> dict[str, Any]:
    with _state_lock:
        return dict(_install_state)


def _update_install_state(**kwargs: Any) -> None:
    with _state_lock:
        _install_state.update(kwargs)
        _install_state["updated_at"] = _utc_now_iso()


def _is_symlink_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            if isjunction(path):
                return True
        except OSError:
            return True
    return False


def _assert_safe_update_file(path: Path, updates_dir: Path) -> None:
    if _is_symlink_or_junction(updates_dir):
        raise ValueError("Refusing to use symlinked or junctioned updates directory")
    if _is_symlink_or_junction(path):
        raise ValueError("Refusing to access symlinked or junctioned update file")
    if path.parent != updates_dir:
        raise ValueError("Update file path is not directly inside updates directory")
    resolved_updates = updates_dir.resolve()
    resolved_path = path.resolve()
    if resolved_path != path or not resolved_path.is_relative_to(resolved_updates):
        raise ValueError("Resolved update file path escaped updates directory")


def _resolve_safe_update_paths(safe_name: str, platform_key: str) -> tuple[Path, Path, Path]:
    validated_name = _validate_asset_filename(safe_name, platform_key)
    project_root = Path(backend_config.PROJECT_ROOT).resolve()
    data_dir_raw = project_root / "data"
    updates_dir_raw = data_dir_raw / "updates"

    for dir_path in (data_dir_raw, updates_dir_raw):
        if _is_symlink_or_junction(dir_path):
            raise ValueError(f"Refusing symlink or junction directory in update path: {dir_path.name}")
        if dir_path.exists() and not dir_path.is_dir():
            raise ValueError(f"Update path component is not a directory: {dir_path.name}")

    updates_dir_raw.mkdir(parents=True, exist_ok=True)

    for dir_path in (data_dir_raw, updates_dir_raw):
        if _is_symlink_or_junction(dir_path):
            raise ValueError(f"Refusing symlink or junction directory in update path: {dir_path.name}")

    expected_updates_dir = (project_root / "data" / "updates").resolve()
    updates_dir = updates_dir_raw.resolve()
    if updates_dir != expected_updates_dir or updates_dir != updates_dir_raw or not updates_dir.is_relative_to(project_root):
        raise ValueError("Resolved updates directory escaped PROJECT_ROOT/data/updates")

    part_raw = updates_dir / f"{validated_name}.part"
    final_raw = updates_dir / validated_name
    if _is_symlink_or_junction(part_raw) or _is_symlink_or_junction(final_raw):
        raise ValueError("Refusing to write update installer through symlink or junction")

    part_path = part_raw.resolve()
    final_path = final_raw.resolve()
    if (
        part_path != part_raw
        or final_path != final_raw
        or not part_path.is_relative_to(updates_dir)
        or not final_path.is_relative_to(updates_dir)
    ):
        raise ValueError("Resolved update path escaped updates directory")
    return updates_dir, part_path, final_path


def _launch_installer(
    final_path: Path,
    updates_dir: Path,
    request_shutdown_cb: Optional[Callable[[], None]],
) -> None:
    _assert_safe_update_file(final_path, updates_dir)
    resolved_final = final_path.resolve()

    if sys.platform == "win32":
        install_dir = (
            Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False)
            else Path(backend_config.PROJECT_ROOT).resolve()
        )
        cmd = [
            str(resolved_final),
            "/SP-",
            "/SILENT",
            "/AUTOUPGRADE",
            f"/DIR={install_dir}",
        ]
        subprocess.Popen(
            cmd,
            shell=False,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB,
        )
        _update_install_state(
            state="installing",
            percent=100.0,
            installer_path=str(resolved_final),
            message="安装包已启动，正在安装新版本并重启 InvestPro...",
            error=None,
        )
        if _SHUTDOWN_DELAY_SECONDS > 0:
            time.sleep(_SHUTDOWN_DELAY_SECONDS)
        if callable(request_shutdown_cb):
            request_shutdown_cb()
        return

    if sys.platform == "darwin":
        subprocess.Popen(
            ["open", str(resolved_final)],
            shell=False,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _update_install_state(
            state="ready_to_install",
            percent=100.0,
            installer_path=str(resolved_final),
            message="安装包已下载并打开，请将 InvestPro.app 拖入「应用程序」文件夹后重新启动",
            error=None,
        )
        return

    _update_install_state(
        state="error",
        installer_path=str(resolved_final),
        message="安装包已下载，但当前系统不支持自动安装",
        error="当前系统不支持自动安装，请前往下载页手动更新",
    )


def _download_and_install_worker(
    asset: dict[str, Any],
    request_shutdown_cb: Optional[Callable[[], None]],
) -> None:
    safe_name = asset["name"]
    expected_sha256 = asset["sha256"]
    expected_size = asset.get("size")
    platform_key = asset["platform"]
    urls = asset["urls"]

    try:
        updates_dir, part_path, final_path = _resolve_safe_update_paths(safe_name, platform_key)
    except Exception as exc:
        _update_install_state(state="error", error=str(exc), message="更新目录校验失败")
        return

    last_error = "下载失败"
    downloaded_ok = False

    for url, src_key, src_label in urls:
        part_path.unlink(missing_ok=True)
        try:
            validated_url = _validate_download_url(url)
            _update_install_state(
                state="downloading",
                active_source=src_key,
                active_source_label=src_label,
                downloaded_bytes=0,
                total_bytes=expected_size or 0,
                percent=0.0,
                message=f"正在从 {src_label} 下载安装包...",
                error=None,
            )

            opener = _build_safe_opener(validator=_validate_download_url)
            req = urllib.request.Request(
                validated_url,
                headers={"User-Agent": f"InvestPro-Updater/{get_app_version()}"},
                method="GET",
            )
            hasher = hashlib.sha256()
            downloaded = 0

            with opener.open(req, timeout=DOWNLOAD_TIMEOUT_SECONDS) as resp:
                raw_cl = resp.headers.get("Content-Length") if resp.headers else None
                content_length = 0
                if raw_cl and raw_cl.strip().isdigit():
                    content_length = int(raw_cl.strip())
                if content_length > MAX_INSTALLER_BYTES:
                    raise ValueError("安装包超过允许的最大体积限制")
                if expected_size is not None and content_length and content_length != expected_size:
                    raise ValueError("安装包大小与清单不一致，已中止下载")

                total = content_length or (expected_size or 0)
                _update_install_state(total_bytes=total)

                _assert_safe_update_file(part_path, updates_dir)
                with open(part_path, "wb") as fp:
                    while True:
                        chunk = resp.read(DOWNLOAD_CHUNK_SIZE)
                        if not chunk:
                            break
                        downloaded += len(chunk)
                        if downloaded > MAX_INSTALLER_BYTES:
                            raise ValueError("安装包超过允许的最大体积限制，已中止下载")
                        hasher.update(chunk)
                        fp.write(chunk)
                        pct = round((downloaded / total) * 100.0, 1) if total > 0 else 0.0
                        _update_install_state(
                            downloaded_bytes=downloaded,
                            total_bytes=total,
                            percent=min(pct, 99.9),
                        )

            _update_install_state(
                state="verifying",
                downloaded_bytes=downloaded,
                message="正在校验安装包完整性 (SHA-256)...",
            )

            if expected_size is not None and downloaded != expected_size:
                part_path.unlink(missing_ok=True)
                last_error = "安装包大小校验失败，已删除损坏文件"
                logger.error("Installer size mismatch from %s: got=%d expected=%d", src_key, downloaded, expected_size)
                continue

            actual_sha256 = hasher.hexdigest().lower()
            if not hmac.compare_digest(actual_sha256, expected_sha256):
                part_path.unlink(missing_ok=True)
                last_error = "安装包 SHA-256 校验失败，已删除损坏文件"
                logger.error(
                    "Installer SHA-256 mismatch from %s: got=%s expected=%s",
                    src_key,
                    actual_sha256,
                    expected_sha256,
                )
                continue

            _assert_safe_update_file(part_path, updates_dir)
            if _is_symlink_or_junction(final_path) or final_path.resolve() != final_path or not final_path.resolve().is_relative_to(updates_dir):
                part_path.unlink(missing_ok=True)
                raise ValueError("Refusing unsafe atomic replace destination")
            os.replace(part_path, final_path)
            downloaded_ok = True
            break
        except Exception as exc:
            part_path.unlink(missing_ok=True)
            last_error = str(exc) or "下载失败"
            logger.warning("Installer download/verify failed from %s: %s", src_key, exc)

    if not downloaded_ok:
        part_path.unlink(missing_ok=True)
        _update_install_state(
            state="error",
            error=last_error,
            message="自动更新失败",
        )
        return

    try:
        _launch_installer(final_path, updates_dir, request_shutdown_cb)
    except Exception as exc:
        logger.exception("Failed to launch installer %s", final_path)
        _update_install_state(
            state="error",
            error=f"启动安装程序失败：{exc}",
            message="自动更新失败",
        )


def start_update_install(request_shutdown_cb: Optional[Callable[[], None]] = None) -> dict[str, Any]:
    """Validate desktop mode and verified manifest, then start background download & upgrade."""
    if not is_desktop_mode():
        raise PermissionError("仅桌面客户端模式支持应用内自动更新")

    platform_key = get_platform_key()
    if platform_key not in _SUPPORTED_AUTO_PLATFORMS:
        raise ValueError(f"当前平台 ({platform_key}) 不支持自动升级")

    with _state_lock:
        if _install_state["state"] in ("downloading", "verifying", "installing"):
            return dict(_install_state)
        cached_asset = dict(_verified_asset) if _verified_asset is not None else None
        cached_result = dict(_check_cache_result) if _check_cache_result is not None else None
        cache_ts = _check_cache_ts

    current_version = get_app_version()
    need_refresh = (
        cached_asset is None
        or cached_result is None
        or cache_ts is None
        or (time.monotonic() - cache_ts) >= CHECK_CACHE_TTL_SECONDS
        or bool(cached_result.get("error"))
        or not bool(cached_result.get("has_update"))
        or not bool(cached_result.get("can_auto_upgrade"))
        or cached_asset.get("platform") != platform_key
        or not is_newer_version(str(cached_asset.get("version") or ""), current_version)
    )
    if need_refresh:
        refresh_res = check_for_updates(force=True)
        if refresh_res.get("error"):
            raise ValueError(str(refresh_res["error"]))
        if not refresh_res.get("has_update") or not refresh_res.get("can_auto_upgrade"):
            raise ValueError("当前没有可用的已校验桌面更新包")

    with _state_lock:
        if _install_state["state"] in ("downloading", "verifying", "installing"):
            return dict(_install_state)
        asset = dict(_verified_asset) if _verified_asset is not None else None
        result = _check_cache_result
        cache_ts_after = _check_cache_ts
        if (
            asset is None
            or result is None
            or cache_ts_after is None
            or (time.monotonic() - cache_ts_after) >= CHECK_CACHE_TTL_SECONDS
            or bool(result.get("error"))
            or not bool(result.get("has_update"))
            or not bool(result.get("can_auto_upgrade"))
            or asset.get("platform") != platform_key
            or not is_newer_version(str(asset.get("version") or ""), get_app_version())
        ):
            raise ValueError("当前没有可用的已校验桌面更新包")

        _install_state.update(
            state="downloading",
            version=asset["version"],
            asset_name=asset["name"],
            active_source=asset["urls"][0][1],
            active_source_label=asset["urls"][0][2],
            downloaded_bytes=0,
            total_bytes=asset.get("size") or 0,
            percent=0.0,
            message="正在准备下载更新包...",
            error=None,
            installer_path=None,
            updated_at=_utc_now_iso(),
        )
        snapshot = dict(_install_state)

    thread = threading.Thread(
        target=_download_and_install_worker,
        args=(asset, request_shutdown_cb),
        name="app-updater-download",
        daemon=True,
    )
    thread.start()
    return snapshot
