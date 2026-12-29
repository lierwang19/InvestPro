"""Regression tests for 2027 trading-calendar upgrade sync and runtime fallback."""
from datetime import datetime as real_datetime
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REAL_CALENDAR = PROJECT_ROOT / "config" / "tdx_trading_calendar.json"
CALENDAR_NAME = "tdx_trading_calendar.json"
CST = ZoneInfo("Asia/Shanghai")


def _make_bundle(tmp_path: Path) -> Path:
    bundle = tmp_path / "bundle"
    config = bundle / "config"
    config.mkdir(parents=True)
    (config / CALENDAR_NAME).write_bytes(REAL_CALENDAR.read_bytes())
    (config / "scoring.yaml").write_text("weights:\n  value: 50\n", encoding="utf-8")
    (config / "strategies").mkdir()
    (config / "strategies" / "demo.yaml").write_text("name: bundled\n", encoding="utf-8")
    return bundle


def _write_old_2026_calendar(path: Path, *, extra_years: dict | None = None) -> None:
    real = json.loads(REAL_CALENDAR.read_text(encoding="utf-8"))
    data = {
        "schema_version": real.get("schema_version", 1),
        "market": real.get("market", "CN_A"),
        "years": {"2026": real["years"]["2026"]},
    }
    if extra_years:
        data["years"].update(extra_years)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def test_seed_first_install_copies_calendar_with_2026_and_2027(tmp_path):
    from desktop.launcher import _seed_user_workspace

    bundle = _make_bundle(tmp_path)
    user_root = tmp_path / "user"

    _seed_user_workspace(bundle, user_root)

    dst = user_root / "config" / CALENDAR_NAME
    assert dst.is_file()
    data = json.loads(dst.read_text(encoding="utf-8"))
    assert "2026" in data["years"]
    assert "2027" in data["years"]
    assert dst.read_bytes() == (bundle / "config" / CALENDAR_NAME).read_bytes()
    assert (user_root / "config" / "scoring.yaml").is_file()


def test_seed_upgrade_merges_2027_preserves_custom_year_and_user_config(tmp_path):
    from desktop.launcher import _seed_user_workspace

    bundle = _make_bundle(tmp_path)
    user_root = tmp_path / "user"
    custom_2028 = {"source": "custom", "closed_ranges": [["2028-01-01", "2028-01-01"]]}
    _write_old_2026_calendar(
        user_root / "config" / CALENDAR_NAME,
        extra_years={"2028": custom_2028},
    )
    user_scoring = user_root / "config" / "scoring.yaml"
    user_scoring.write_text("weights:\n  value: 99\n", encoding="utf-8")
    user_strategy = user_root / "config" / "strategies" / "demo.yaml"
    user_strategy.parent.mkdir(parents=True, exist_ok=True)
    user_strategy.write_text("name: user-custom\n", encoding="utf-8")

    _seed_user_workspace(bundle, user_root)

    data = json.loads((user_root / "config" / CALENDAR_NAME).read_text(encoding="utf-8"))
    bundled = json.loads((bundle / "config" / CALENDAR_NAME).read_text(encoding="utf-8"))
    assert "2027" in data["years"]
    assert data["years"]["2027"] == bundled["years"]["2027"]
    assert data["years"]["2026"] == bundled["years"]["2026"]
    assert data["years"]["2028"] == custom_2028
    assert user_scoring.read_text(encoding="utf-8") == "weights:\n  value: 99\n"
    assert user_strategy.read_text(encoding="utf-8") == "name: user-custom\n"


def test_seed_second_run_is_idempotent(tmp_path):
    from desktop.launcher import _seed_user_workspace

    bundle = _make_bundle(tmp_path)
    user_root = tmp_path / "user"
    _write_old_2026_calendar(user_root / "config" / CALENDAR_NAME)

    _seed_user_workspace(bundle, user_root)
    dst = user_root / "config" / CALENDAR_NAME
    first_bytes = dst.read_bytes()
    os.utime(dst, (1_000_000_000, 1_000_000_000))

    _seed_user_workspace(bundle, user_root)

    assert dst.read_bytes() == first_bytes
    assert dst.stat().st_mtime == 1_000_000_000


@pytest.mark.parametrize(
    "corrupt_content",
    [
        "{not valid json",
        json.dumps({"schema_version": 1, "years": ["2026"]}),
        json.dumps({"schema_version": 1}),
    ],
)
def test_seed_repairs_corrupt_user_calendar(tmp_path, corrupt_content):
    from desktop.launcher import _seed_user_workspace

    bundle = _make_bundle(tmp_path)
    user_root = tmp_path / "user"
    dst = user_root / "config" / CALENDAR_NAME
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(corrupt_content, encoding="utf-8")

    _seed_user_workspace(bundle, user_root)

    data = json.loads(dst.read_text(encoding="utf-8"))
    bundled = json.loads((bundle / "config" / CALENDAR_NAME).read_text(encoding="utf-8"))
    assert data == bundled


def test_sync_calendar_failure_does_not_block_startup(tmp_path, monkeypatch):
    from desktop import launcher

    bundle = _make_bundle(tmp_path)
    user_root = tmp_path / "user"

    def _boom(*_args, **_kwargs):
        raise PermissionError("read-only")

    monkeypatch.setattr(launcher, "_atomic_write_json", _boom)
    _write_old_2026_calendar(user_root / "config" / CALENDAR_NAME)

    launcher._seed_user_workspace(bundle, user_root)

    # Old file kept intact, other seeding still completed.
    data = json.loads((user_root / "config" / CALENDAR_NAME).read_text(encoding="utf-8"))
    assert "2027" not in data["years"]
    assert (user_root / "config" / "scoring.yaml").is_file()


class _FixedDateTime(real_datetime):
    fixed: real_datetime = real_datetime(2027, 1, 1, 10, 0, tzinfo=CST)

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return cls.fixed.replace(tzinfo=None)
        return cls.fixed.astimezone(tz)


def _patch_worker(monkeypatch, *, root: Path, code_root: Path) -> None:
    from operations import data_center_worker

    monkeypatch.setattr(data_center_worker, "ROOT", root)
    monkeypatch.setattr(data_center_worker, "_CODE_ROOT", code_root)
    monkeypatch.setattr(data_center_worker, "datetime", _FixedDateTime)


def _fake_roots(tmp_path: Path, *, with_user_calendar: bool) -> tuple[Path, Path]:
    root = tmp_path / "user_root"
    root.mkdir()
    code_root = tmp_path / "code_root"
    (code_root / "config").mkdir(parents=True)
    (code_root / "config" / CALENDAR_NAME).write_bytes(REAL_CALENDAR.read_bytes())
    if with_user_calendar:
        _write_old_2026_calendar(root / "config" / CALENDAR_NAME)
    return root, code_root


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (real_datetime(2027, 1, 2, 10, 0, tzinfo=CST), "2026-12-31"),
        (real_datetime(2027, 1, 4, 17, 0, tzinfo=CST), "2027-01-04"),
    ],
)
def test_latest_session_falls_back_when_user_calendar_only_has_2026(
    tmp_path, monkeypatch, moment, expected
):
    from operations import data_center_worker

    root, code_root = _fake_roots(tmp_path, with_user_calendar=True)
    user_data = json.loads((root / "config" / CALENDAR_NAME).read_text(encoding="utf-8"))
    assert "2027" not in user_data["years"]
    _patch_worker(monkeypatch, root=root, code_root=code_root)
    _FixedDateTime.fixed = moment

    assert data_center_worker.latest_session() == expected


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (real_datetime(2027, 1, 2, 10, 0, tzinfo=CST), "2026-12-31"),
        (real_datetime(2027, 1, 4, 17, 0, tzinfo=CST), "2027-01-04"),
    ],
)
def test_latest_session_falls_back_when_user_calendar_missing(
    tmp_path, monkeypatch, moment, expected
):
    from operations import data_center_worker

    root, code_root = _fake_roots(tmp_path, with_user_calendar=False)
    _patch_worker(monkeypatch, root=root, code_root=code_root)
    _FixedDateTime.fixed = moment

    assert data_center_worker.latest_session() == expected
