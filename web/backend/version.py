# -*- coding: utf-8 -*-
"""Single source of truth for InvestPro application version and runtime metadata."""
from __future__ import annotations

import os
from pathlib import Path
import platform
import re
import sys
from typing import Optional

DEFAULT_APP_VERSION = "1.0.7"

_CORE_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_IDENT_RE = re.compile(r"^[0-9A-Za-z-]+$")


def _normalize_version(raw: Optional[str]) -> str:
    if not isinstance(raw, str):
        return ""
    value = raw.strip()
    if value[:1] in ("v", "V"):
        value = value[1:].strip()
    return value


def get_app_version() -> str:
    """Resolve current app version: env -> frozen bundle VERSION -> repo VERSION -> default."""
    env_val = _normalize_version(os.environ.get("MIS_APP_VERSION"))
    if env_val:
        return env_val

    if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
        bundle_file = Path(sys._MEIPASS) / "VERSION"
        try:
            bundle_val = _normalize_version(bundle_file.read_text(encoding="utf-8"))
            if bundle_val:
                return bundle_val
        except OSError:
            pass

    repo_file = Path(__file__).resolve().parents[2] / "VERSION"
    try:
        repo_val = _normalize_version(repo_file.read_text(encoding="utf-8"))
        if repo_val:
            return repo_val
    except OSError:
        pass

    return DEFAULT_APP_VERSION


def parse_semver(version: str):
    """Parse a SemVer string into a comparable tuple, or return None if malformed.

    Accepts at most one leading 'v'/'V', ignores valid '+build' metadata, and orders
    pre-release tags before the corresponding release (e.g. 1.0.5-rc1 < 1.0.5).
    """
    if not isinstance(version, str):
        return None
    text = version.strip()
    if not text:
        return None
    if text[0] in ("v", "V"):
        text = text[1:]
        if not text:
            return None

    if "+" in text:
        main_part, build_meta = text.split("+", 1)
        if not build_meta:
            return None
        for seg in build_meta.split("."):
            if not seg or not _IDENT_RE.fullmatch(seg):
                return None
    else:
        main_part = text

    if "-" in main_part:
        core, pre_str = main_part.split("-", 1)
    else:
        core, pre_str = main_part, None

    match = _CORE_SEMVER_RE.fullmatch(core)
    if not match:
        return None
    major, minor, patch = (int(match.group(1)), int(match.group(2)), int(match.group(3)))

    if pre_str is None:
        return (major, minor, patch, 1, ())

    if not pre_str:
        return None
    pre_parts = []
    for part in pre_str.split("."):
        if not part or not _IDENT_RE.fullmatch(part):
            return None
        if part.isdigit():
            pre_parts.append((0, int(part)))
        else:
            pre_parts.append((1, part))
    return (major, minor, patch, 0, tuple(pre_parts))


def is_newer_version(latest: str, current: str) -> bool:
    """Return True strictly when latest and current parse as SemVer and latest > current."""
    p_latest = parse_semver(latest)
    p_current = parse_semver(current)
    if p_latest is None or p_current is None:
        return False
    return p_latest > p_current


def is_desktop_mode() -> bool:
    """Return True when running inside the packaged desktop client."""
    return os.environ.get("MIS_DESKTOP_MODE", "").strip() == "1"


def get_platform_key() -> str:
    """Return normalized updater platform key for the current host."""
    if sys.platform == "win32":
        return "win64"
    if sys.platform == "darwin":
        arch = platform.machine().lower()
        if arch in ("arm64", "aarch64"):
            return "mac_arm64"
        if arch in ("x86_64", "amd64"):
            return "mac_x64"
    return "linux"
