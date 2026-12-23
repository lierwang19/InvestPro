# -*- coding: utf-8 -*-
"""Regression tests for official-channel missed-schedule catchup."""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

CST = ZoneInfo("Asia/Shanghai")


def _resolve_observation_target(frozen: datetime, *, extra_args=None):
    from scripts.tools import tdx_observation as obs

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = frozen.astimezone(tz) if tz is not None else frozen.replace(tzinfo=None)
            return base

    captured = {}

    def _fake_run_channel(config, channel, target, baseline, full_backfill=False):
        captured["channel"] = channel
        captured["target"] = target
        return 0

    argv = ["tdx_observation.py", "run", "--channel", "official"] + list(extra_args or [])
    with patch.object(obs, "load_config", return_value={"calendar": "config/tdx_trading_calendar.json"}), \
         patch.object(obs, "datetime", _FrozenDatetime), \
         patch.object(obs, "run_channel", side_effect=_fake_run_channel), \
         patch.object(sys, "argv", argv):
        rc = obs.main()
    assert rc == 0
    return captured["target"]


def test_observation_default_target_trading_day_after_close():
    assert _resolve_observation_target(datetime(2026, 10, 28, 17, 0, tzinfo=CST)) == date(2026, 10, 28)


def test_observation_default_target_trading_day_before_close():
    assert _resolve_observation_target(datetime(2026, 10, 28, 10, 0, tzinfo=CST)) == date(2026, 10, 27)


def test_observation_default_target_weekend_after_close_uses_latest_trading_day():
    # Saturday 17:00 -> Friday 2026-10-30, never the non-trading Saturday.
    assert _resolve_observation_target(datetime(2026, 10, 31, 17, 0, tzinfo=CST)) == date(2026, 10, 30)


def test_observation_default_target_holiday_after_close_uses_latest_trading_day():
    # 2026-10-05 is inside the National Day closed range; previous session is 2026-09-30.
    assert _resolve_observation_target(datetime(2026, 10, 5, 17, 0, tzinfo=CST)) == date(2026, 9, 30)


def _prepare_worker_root(tmp_path):
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    (root / "data/data_center").mkdir(parents=True)
    (root / "data/market.db").write_bytes(b"")
    (root / "config/tdx_production.json").write_text(
        json.dumps({"canonical_database": "data/market.db", "canonical_valuation": False}),
        encoding="utf-8",
    )
    return root


def _fail_publish(*args, **kwargs):
    raise ValueError("publish failed")


def _run_worker_main(worker, root, *, container=False, publish_side_effect=None,
                     existing=None, auto_collect=None, execute=None):
    publish_mock = MagicMock(side_effect=publish_side_effect or _fail_publish)
    auto_mock = MagicMock(return_value={"signature": "auto-collected"}) if auto_collect is None else auto_collect
    existing_mock = MagicMock(return_value=existing)
    ctx = [
        patch.object(worker, "ROOT", root),
        patch.object(worker, "_in_container_mode", return_value=container),
        patch.object(worker, "_ensure_no_unreaped_container_run"),
        patch.object(worker, "_recover_pending_backup_evictions"),
        patch.object(worker, "process_industry_pull_request"),
        patch.object(worker, "_ensure_no_unreaped_runtime_run"),
        patch.object(worker, "jobs", return_value=[]),
        patch.object(worker, "latest_session", return_value="2026-10-28"),
        patch.object(worker, "ensure_backup"),
        patch.object(worker, "publish", publish_mock),
        patch.object(worker, "_existing_market_publication", existing_mock),
        patch.object(worker, "auto_market_pb"),
        patch.object(worker, "auto_industry_sync"),
    ]
    if auto_mock is not False:
        ctx.append(patch.object(worker, "_auto_collect_official", auto_mock))
    if execute is not None:
        ctx.append(patch.object(worker, "execute", execute))
    return publish_mock, auto_mock, existing_mock, ctx


@pytest.mark.parametrize("container", [False, True])
def test_worker_main_auto_collects_official_when_both_publishes_fail(tmp_path, container):
    from operations import data_center_worker as worker

    root = _prepare_worker_root(tmp_path)
    publish_mock, auto_mock, existing_mock, ctx = _run_worker_main(
        worker, root, container=container, existing=None,
    )
    for item in ctx:
        item.start()
    try:
        worker.main()
    finally:
        for item in reversed(ctx):
            item.stop()

    # Official first, desktop backup second, then shared official auto-collect fallback.
    assert publish_mock.call_count == 2
    assert publish_mock.call_args_list[0].args == (root, "2026-10-28")
    assert publish_mock.call_args_list[0].kwargs == {}
    assert publish_mock.call_args_list[1].args == (root, "2026-10-28")
    assert publish_mock.call_args_list[1].kwargs == {"channel": "desktop"}
    existing_mock.assert_called_once_with("2026-10-28")
    auto_mock.assert_called_once_with("2026-10-28")
    publication = json.loads((root / "data/data_center/publication.json").read_text(encoding="utf-8"))
    assert publication["status"] == "ok"
    assert publication["result"] == {"signature": "auto-collected"}


def test_worker_main_skips_auto_collect_when_publication_exists(tmp_path):
    from operations import data_center_worker as worker

    root = _prepare_worker_root(tmp_path)
    existing = {"status": "unchanged", "as_of": "2026-10-28", "source": "official", "signature": "sig"}
    _, auto_mock, _, ctx = _run_worker_main(worker, root, existing=existing)
    for item in ctx:
        item.start()
    try:
        worker.main()
    finally:
        for item in reversed(ctx):
            item.stop()

    auto_mock.assert_not_called()
    publication = json.loads((root / "data/data_center/publication.json").read_text(encoding="utf-8"))
    assert publication["status"] == "ok"
    assert publication["result"] == existing


def test_worker_main_respects_auto_collect_error_cooldown(tmp_path):
    from operations import data_center_worker as worker

    root = _prepare_worker_root(tmp_path)
    calls = []

    def _failing_execute(job):
        calls.append(job)
        raise ValueError("official auto collect boom")

    publish_mock, _, _, ctx = _run_worker_main(
        worker, root, auto_collect=False, execute=_failing_execute,
    )
    for item in ctx:
        item.start()
    try:
        worker.main()
        marker = json.loads((root / "data/data_center/auto-official.json").read_text(encoding="utf-8"))
        assert marker["status"] == "error"
        assert marker["as_of"] == "2026-10-28"
        first_publication = json.loads((root / "data/data_center/publication.json").read_text(encoding="utf-8"))
        assert first_publication["status"] == "error"
        assert "boom" in first_publication["message"]

        # Second run inside the 15-minute window must not call execute again.
        worker.main()
        marker_after = json.loads((root / "data/data_center/auto-official.json").read_text(encoding="utf-8"))
        second_publication = json.loads((root / "data/data_center/publication.json").read_text(encoding="utf-8"))
    finally:
        for item in reversed(ctx):
            item.stop()

    assert len(calls) == 1
    assert marker_after["checked_at"] == marker["checked_at"]
    assert publish_mock.call_count == 4
    assert second_publication["status"] == "error"
    assert "15 分钟" in second_publication["message"] or "boom" in second_publication["message"]


def test_worker_auto_collect_retries_after_cooldown_expires(tmp_path):
    from operations import data_center_worker as worker

    root = _prepare_worker_root(tmp_path)
    marker_path = root / "data/data_center/auto-official.json"
    old = (datetime.now().astimezone() - timedelta(minutes=20)).isoformat()
    marker_path.write_text(
        json.dumps({"as_of": "2026-10-28", "status": "error", "checked_at": old, "message": "previous"}),
        encoding="utf-8",
    )
    execute_mock = MagicMock(return_value={"signature": "recovered"})
    with patch.object(worker, "ROOT", root), patch.object(worker, "execute", execute_mock):
        result = worker._auto_collect_official("2026-10-28")

    assert result == {"signature": "recovered"}
    execute_mock.assert_called_once_with(
        {"kind": "official", "target_day": "2026-10-28", "require_publication": True}
    )
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    assert marker["status"] == "ok"
    assert marker["result"] == {"signature": "recovered"}


def test_worker_auto_collect_legacy_alias_preserved():
    from operations import data_center_worker as worker

    assert worker._auto_collect_official_in_container is worker._auto_collect_official


def test_worker_auto_valuation_host_mode_without_observation_db(tmp_path):
    from operations import data_center_worker as worker

    root = tmp_path / "repo"
    (root / "data/data_center").mkdir(parents=True)
    calls = []
    with patch.object(worker, "ROOT", root), \
         patch.object(worker, "_in_container_mode", return_value=False), \
         patch("subprocess.check_output", return_value="model-v-test\n") as check_output_mock, \
         patch.object(worker, "_run_container_compute", side_effect=lambda args, **kw: calls.append(list(args))):
        worker.auto_valuation("2026-10-28", {"signature": "pub-sig"})

    check_output_mock.assert_called_once()

    marker = json.loads((root / "data/data_center/valuation-auto.json").read_text(encoding="utf-8"))
    assert marker["status"] == "ok"
    assert marker["signature"][0] == "pub-sig"
    assert marker["signature"][1] is None
    assert calls == [["--auto-valuation", "2026-10-28"]]


def test_worker_auto_valuation_ignores_unreadable_observation_db(tmp_path):
    from operations import data_center_worker as worker

    root = tmp_path / "repo"
    (root / "data/data_center").mkdir(parents=True)
    obs_db = root / "data/tdx_observation/observation.sqlite"
    obs_db.parent.mkdir(parents=True)
    obs_db.write_text("not a sqlite database", encoding="utf-8")
    with patch.object(worker, "ROOT", root), \
         patch.object(worker, "_in_container_mode", return_value=True), \
         patch.object(worker, "_run_container_compute"), \
         patch.dict(sys.modules, {"web.backend.services.valuation_data": MagicMock(MODEL_VERSION="m")}):
        worker.auto_valuation("2026-10-28", {"signature": "pub-sig"})

    marker = json.loads((root / "data/data_center/valuation-auto.json").read_text(encoding="utf-8"))
    assert marker["status"] == "ok"
    assert marker["signature"][1] is None


def test_auto_collect_official_bypasses_already_up_to_date_shortcut(tmp_path):
    from operations import data_center_worker as worker

    root = tmp_path / "repo"
    (root / "data/data_center").mkdir(parents=True)
    prod_status = MagicMock(return_value={"day_rows": 5000})
    launch = MagicMock(return_value=("ver-sha", MagicMock(returncode=0)))
    publish_mock = MagicMock(return_value={"signature": "published", "unchanged": False})
    with patch.object(worker, "ROOT", root), \
         patch.object(worker, "ensure_backup"), \
         patch.object(worker, "_production_market_day_status", prod_status), \
         patch.object(worker, "_launch_tdx_runtime", launch), \
         patch.object(worker, "publish", publish_mock):
        result = worker._auto_collect_official("2026-10-28")

    prod_status.assert_not_called()
    launch.assert_called_once_with(
        "official", ["--date", "2026-10-28", "--no-notify"], timeout=1800
    )
    assert "--full-backfill" not in launch.call_args.args[1]
    publish_mock.assert_called_once_with(
        root, "2026-10-28", channel="official", runtime_version="ver-sha"
    )
    assert result == {"signature": "published", "unchanged": False}


def test_execute_official_shortcut_preserved_without_require_publication(tmp_path):
    from operations import data_center_worker as worker

    root = tmp_path / "repo"
    (root / "data/data_center").mkdir(parents=True)
    prod_status = MagicMock(return_value={"day_rows": 5000})
    launch = MagicMock(return_value=("ver-sha", MagicMock(returncode=0)))
    publish_mock = MagicMock(return_value={"signature": "published"})
    with patch.object(worker, "ROOT", root), \
         patch.object(worker, "ensure_backup"), \
         patch.object(worker, "_production_market_day_status", prod_status), \
         patch.object(worker, "_launch_tdx_runtime", launch), \
         patch.object(worker, "publish", publish_mock):
        result = worker.execute({"kind": "official", "target_day": "2026-10-28"})

    prod_status.assert_called_once_with(root, "2026-10-28")
    assert result["already_up_to_date"] is True
    assert result["unchanged"] is True
    launch.assert_not_called()
    publish_mock.assert_not_called()
