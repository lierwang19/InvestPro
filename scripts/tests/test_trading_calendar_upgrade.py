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


@pytest.mark.parametrize(
    ("iso_day", "expected"),
    [
        ("2026-12-31", True),
        ("2027-01-01", False),  # 元旦（周五）
        ("2027-01-02", False),
        ("2027-01-03", False),
        ("2027-01-04", True),   # 2027 首个交易日（周一）
        ("2027-02-04", True),   # 春节前最后一个交易日（周四）
        ("2027-02-05", False),  # 春节休市（周五）
        ("2027-02-08", False),  # 春节休市（周一）
        ("2027-02-12", False),  # 春节休市（周五）
        ("2027-02-14", False),  # 周日
        ("2027-02-15", True),   # 春节后开市（周一）
        ("2027-04-05", False),  # 清明（周一）
        ("2027-05-03", False),  # 劳动节（周一）
        ("2027-06-09", False),  # 端午（周三）
        ("2027-09-15", False),  # 中秋（周三）
        ("2027-10-01", False),  # 国庆（周五）
        ("2027-10-07", False),  # 国庆（周四）
        ("2027-10-08", True),   # 国庆后开市（周五）
    ],
)
def test_backend_is_a_trading_day_2027_holidays(iso_day, expected):
    from datetime import date
    from web.backend.services import trading_calendar

    trading_calendar.clear_calendar_cache()
    assert trading_calendar.is_a_trading_day(date.fromisoformat(iso_day)) is expected


def test_backend_is_a_trading_day_historical_and_hk_unaffected():
    from datetime import date
    from web.backend.services import trading_calendar

    trading_calendar.clear_calendar_cache()
    # 2025 不在本地 JSON 中，回退 exchange-calendars XSHG 仍准确识别国庆休市
    assert trading_calendar.is_a_trading_day(date(2025, 10, 1)) is False
    assert trading_calendar.is_a_trading_day(date(2025, 10, 9)) is True
    # 港股 XHKG 保持规则型日历不受影响
    assert trading_calendar.is_hk_trading_day(date(2027, 1, 1)) is False
    assert trading_calendar.is_hk_trading_day(date(2027, 1, 4)) is True


@pytest.mark.parametrize("user_state", ["stale_2026", "missing", "corrupt"])
def test_backend_is_a_trading_day_falls_back_to_bundled_calendar(
    tmp_path, monkeypatch, user_state
):
    from datetime import date
    from web.backend.services import trading_calendar

    user_root = tmp_path / "user_root"
    user_root.mkdir()
    if user_state == "stale_2026":
        _write_old_2026_calendar(user_root / "config" / CALENDAR_NAME)
    elif user_state == "corrupt":
        dst = user_root / "config" / CALENDAR_NAME
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text("{corrupt", encoding="utf-8")

    monkeypatch.setenv("MIS_PROJECT_ROOT", str(user_root))
    trading_calendar.clear_calendar_cache()

    assert trading_calendar.is_a_trading_day(date(2027, 1, 1)) is False
    assert trading_calendar.is_a_trading_day(date(2027, 2, 8)) is False
    assert trading_calendar.is_a_trading_day(date(2027, 1, 4)) is True


def test_backend_is_a_trading_day_works_without_exchange_calendars(monkeypatch):
    from datetime import date
    from web.backend.services import trading_calendar

    monkeypatch.setattr(trading_calendar, "_XCALS_AVAILABLE", False)
    trading_calendar.clear_calendar_cache()

    assert trading_calendar.is_a_trading_day(date(2027, 1, 1)) is False
    assert trading_calendar.is_a_trading_day(date(2027, 2, 8)) is False
    assert trading_calendar.is_a_trading_day(date(2027, 1, 4)) is True


def test_compute_daily_price_gaps_skips_2027_holidays():
    import sqlite3
    from web.backend.services import trading_calendar

    trading_calendar.clear_calendar_cache()
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE daily_price (ts_code TEXT, trade_date TEXT)")
    # 跨年窗口 2026-12-30 ~ 2027-01-04：仅有 12-30、12-31、01-04 三个交易日
    con.executemany(
        "INSERT INTO daily_price (ts_code, trade_date) VALUES (?, ?)",
        [
            ("600000.SH", "2026-12-30"),
            ("600000.SH", "2026-12-31"),
            ("600000.SH", "2027-01-04"),
        ],
    )
    res = trading_calendar.compute_daily_price_gaps(
        con,
        {"600000.SH": "1999-11-10"},
        "2027-01-04",
        window_cal_days=5,
    )
    assert res["expected_days"] == ["2026-12-30", "2026-12-31", "2027-01-04"]
    assert res["gaps_by_day"] == {}
    assert res["gaps_by_code"] == {}
    assert res["target_day_missing"] == set()
    con.close()


def test_backend_hot_reload_same_day_without_clearing_cache(tmp_path, monkeypatch):
    """长驻进程先查询某日后，磁盘日历热更新应立即对同日生效（不被日期缓存屏蔽）。"""
    from datetime import date
    from web.backend.services import trading_calendar

    user_root = tmp_path / "user_root"
    cal_path = user_root / "config" / CALENDAR_NAME
    cal_path.parent.mkdir(parents=True, exist_ok=True)
    # 初始：2028 未录入 -> 2028-01-03（周一）按周末过滤返回 True
    _write_old_2026_calendar(cal_path)

    monkeypatch.setenv("MIS_PROJECT_ROOT", str(user_root))
    monkeypatch.setattr(trading_calendar, "_CODE_ROOT", tmp_path / "empty_code_root")
    trading_calendar.clear_calendar_cache()

    target = date(2028, 1, 3)  # 周一
    assert trading_calendar.is_a_trading_day(target) is True

    # 热更新磁盘：补充 2028-01-03 休市（同时确保 mtime_ns 变化）
    updated = json.loads(cal_path.read_text(encoding="utf-8"))
    updated["years"]["2028"] = {"closed_ranges": [["2028-01-01", "2028-01-03"]]}
    cal_path.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
    st = cal_path.stat()
    os.utime(cal_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    # 不调用 clear_calendar_cache()，同日查询立即反映新日历
    assert trading_calendar.is_a_trading_day(target) is False

    # 再次热更新磁盘：通过原子替换写入同大小且故意保持相同 mtime 的新文件（检验 inode/ctime 感知）
    updated["years"]["2028"] = {"closed_ranges": [["2028-01-01", "2028-01-02"]]}
    tmp_new = cal_path.with_suffix(".tmp")
    tmp_new.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
    os.utime(tmp_new, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    os.replace(tmp_new, cal_path)

    assert trading_calendar.is_a_trading_day(target) is True


@pytest.mark.parametrize(
    "bad_ranges",
    [
        [],                               # 空休市表不得抢占官方兜底
        [["bad-date", "2027-01-03"]],
        [["2027-01-03", "2027-01-01"]],   # 起止倒挂
        [["2026-01-01", "2026-01-03"]],   # 归属年份不匹配
        [["2027-1-1", "2027-01-03"]],     # 非标准 YYYY-MM-DD
        "not-a-list",
    ],
)
def test_backend_semantic_corrupt_year_falls_back_to_bundled(
    tmp_path, monkeypatch, caplog, bad_ranges
):
    from datetime import date
    from web.backend.services import trading_calendar

    user_root = tmp_path / "user_root"
    cal_path = user_root / "config" / CALENDAR_NAME
    cal_path.parent.mkdir(parents=True, exist_ok=True)
    cal_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "years": {
                    "2027": {"closed_ranges": bad_ranges},
                },
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("MIS_PROJECT_ROOT", str(user_root))
    trading_calendar.clear_calendar_cache()

    with caplog.at_level("WARNING", logger="web.backend.services.trading_calendar"):
        assert trading_calendar.is_a_trading_day(date(2027, 1, 1)) is False
        assert trading_calendar.is_a_trading_day(date(2027, 2, 8)) is False

    assert any("2027" in rec.message for rec in caplog.records)


def test_backend_frozen_meipass_fallback(tmp_path, monkeypatch):
    import sys
    from datetime import date
    from web.backend.services import trading_calendar

    user_root = tmp_path / "user_root"
    _write_old_2026_calendar(user_root / "config" / CALENDAR_NAME)

    meipass_dir = tmp_path / "meipass"
    (meipass_dir / "config").mkdir(parents=True)
    (meipass_dir / "config" / CALENDAR_NAME).write_bytes(REAL_CALENDAR.read_bytes())

    monkeypatch.setenv("MIS_PROJECT_ROOT", str(user_root))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass_dir), raising=False)
    monkeypatch.setattr(trading_calendar, "_CODE_ROOT", tmp_path / "empty_code_root")
    trading_calendar.clear_calendar_cache()

    assert trading_calendar.is_a_trading_day(date(2027, 1, 1)) is False
    assert trading_calendar.is_a_trading_day(date(2027, 1, 4)) is True


@pytest.mark.parametrize("mounted_state", ["stale_2026", "missing", "corrupt"])
def test_backend_workstation_mount_shadow_falls_back_to_bundled_config(
    tmp_path, monkeypatch, mounted_state
):
    """模拟 workstation ./config:/app/config 挂载遮蔽时，仍能回退到镜像内 .bundled_config 副本。"""
    from datetime import date
    from web.backend.services import trading_calendar

    code_root = tmp_path / "app"
    (code_root / ".bundled_config").mkdir(parents=True)
    (code_root / ".bundled_config" / CALENDAR_NAME).write_bytes(REAL_CALENDAR.read_bytes())

    mounted_cal = code_root / "config" / CALENDAR_NAME
    if mounted_state == "stale_2026":
        _write_old_2026_calendar(mounted_cal)
    elif mounted_state == "corrupt":
        mounted_cal.parent.mkdir(parents=True, exist_ok=True)
        mounted_cal.write_text("{broken", encoding="utf-8")

    monkeypatch.delenv("MIS_PROJECT_ROOT", raising=False)
    monkeypatch.setattr(trading_calendar, "_CODE_ROOT", code_root)
    trading_calendar.clear_calendar_cache()

    assert trading_calendar.is_a_trading_day(date(2027, 1, 1)) is False
    assert trading_calendar.is_a_trading_day(date(2027, 2, 8)) is False
    assert trading_calendar.is_a_trading_day(date(2027, 1, 4)) is True


def test_backend_degraded_warning_rate_limited_when_xcals_missing(monkeypatch, caplog):
    from datetime import date
    from web.backend.services import trading_calendar

    monkeypatch.setattr(trading_calendar, "_XCALS_AVAILABLE", False)
    trading_calendar.clear_calendar_cache()

    with caplog.at_level("WARNING", logger="web.backend.services.trading_calendar"):
        assert trading_calendar.is_a_trading_day(date(2028, 1, 3)) is True
        assert trading_calendar.is_a_trading_day(date(2028, 1, 4)) is True

    degraded_logs = [r for r in caplog.records if "XSHG" in r.message and "2028" in r.message]
    assert len(degraded_logs) == 1


def test_backend_concurrent_clear_cache_and_queries():
    import threading
    from datetime import date
    from web.backend.services import trading_calendar

    errors: list[Exception] = []
    stop = threading.Event()

    def _reader() -> None:
        try:
            for _ in range(100):
                assert trading_calendar.is_a_trading_day(date(2027, 1, 1)) is False
                assert trading_calendar.is_hk_trading_day(date(2027, 1, 1)) is False
        except Exception as exc:
            errors.append(exc)

    def _clearer() -> None:
        try:
            while not stop.is_set():
                trading_calendar.clear_calendar_cache()
        except Exception as exc:
            errors.append(exc)

    clearer = threading.Thread(target=_clearer)
    readers = [threading.Thread(target=_reader) for _ in range(4)]
    clearer.start()
    for t in readers:
        t.start()
    for t in readers:
        t.join()
    stop.set()
    clearer.join()

    assert errors == []
