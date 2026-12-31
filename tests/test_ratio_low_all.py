"""Focused checks for ratio-adjusted all-time low across local, production and analysis."""
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from scripts.etl.tdx_sync.repository import LocalRepository
from scripts.etl.tdx_sync.shadow import ShadowStore
from web.backend.api import analysis
from web.backend.services import production_market as market
from web.backend.services.local_market import LocalMarketAdapter

STOCK = '600000.SH'
AS_OF = '2026-01-05'

# Early low 20, later closes 40/100, then a 30/share cash dividend on 2026-01-05.
# Affine mode subtracts 30 from all history: early low becomes -10.
# Ratio mode multiplies history by 0.7: early low becomes 14 (strictly positive).
BARS = (
    ('2005-01-05', 20),
    ('2024-06-03', 40),
    ('2025-12-31', 100),
    ('2026-01-05', 99),
)


# Edge fixtures where the early low multiplied by the ratio is fractional-cent or sub-cent.
EDGE_CASES = {
    'fractional_cent': (
        (('2005-01-05', 0.617), ('2024-06-03', 200), ('2025-12-31', 100), ('2026-01-05', 20)),
        800, 0.1234, 0.12,
    ),
    'sub_cent': (
        (('2005-01-05', 0.01), ('2024-06-03', 200), ('2025-12-31', 100), ('2026-01-05', 10)),
        900, 0.001, 0.001,
    ),
}


def _seed_store(store, *, event=None, bars=BARS, cash_per10=300):
    for day, close in bars:
        key = day.replace('-', '')
        store.replace(
            'daily', key, key,
            [dict(ts_code=STOCK, trade_date=day, open=close, high=close, low=close,
                  close=close, volume=100, amount=close * 100, status='traded')],
            dict(trade_date=day),
        )
    if event is None:
        event = dict(ts_code=STOCK, event_date='2026-01-05', category=1,
                     value1=cash_per10, value2=0, value3=0, value4=0)
    store.replace('gbbq', 'current', 'event', [event], {})


class LocalMarketRatioLowAllTests(unittest.TestCase):
    def _reference(self, *, event=None):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'official.sqlite'
            store = ShadowStore(database)
            _seed_store(store, event=event)
            store.close()
            with LocalRepository(database) as repo:
                return LocalMarketAdapter(repo).reference_metrics(STOCK, AS_OF)

    def test_ratio_all_low_is_positive_while_recent_lows_stay_affine(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'official.sqlite'
            store = ShadowStore(database)
            _seed_store(store)
            store.close()
            with LocalRepository(database) as repo:
                affine_bars = repo.adjusted(STOCK, '19900101', AS_OF, mode='affine')['bars']
                self.assertEqual(min(bar.low for bar in affine_bars), -10)
                result = LocalMarketAdapter(repo).reference_metrics(STOCK, AS_OF)

        data, metadata = result['data'], result['metadata']
        # 1y/3y windows still use affine adjustment.
        self.assertEqual(data['low_252d'], 70)
        self.assertEqual(data['low_756d'], 10)
        # All-time low uses proportional adjustment and stays strictly positive.
        self.assertEqual(data['low_all'], 14)
        self.assertEqual(data['low_all_exact'], 14)
        self.assertGreater(data['low_all'], 0)
        self.assertEqual(data['reference_errors'], {})
        self.assertEqual(metadata['low_basis'], 'qfq_affine')
        self.assertEqual(metadata['low_all_basis'], 'qfq_ratio')

    def test_unsupported_historical_action_reports_low_all_error(self):
        unsupported = dict(ts_code=STOCK, event_date='2006-01-05', category=15,
                           value1=0, value2=0, value3=10, value4=0)
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'official.sqlite'
            store = ShadowStore(database)
            _seed_store(store, event=unsupported)
            store.close()
            with LocalRepository(database) as repo:
                adapter = LocalMarketAdapter(repo)
                data = adapter.reference_metrics(STOCK, AS_OF)['data']
        self.assertIsNone(data['low_all'])
        self.assertIsNone(data['low_all_exact'])
        self.assertEqual(set(data['reference_errors']), {'low_all'})
        self.assertIn('2006-01-05', data['reference_errors']['low_all'])

    def test_fractional_and_sub_cent_proportional_lows_survive(self):
        for name, (bars, cash_per10, expected_exact, expected_low) in EDGE_CASES.items():
            with self.subTest(case=name):
                with tempfile.TemporaryDirectory() as directory:
                    database = Path(directory) / 'official.sqlite'
                    store = ShadowStore(database)
                    _seed_store(store, bars=bars, cash_per10=cash_per10)
                    store.close()
                    with LocalRepository(database) as repo:
                        quantized_bars = repo.adjusted(STOCK, '19900101', AS_OF, mode='ratio')['bars']
                        data = LocalMarketAdapter(repo).reference_metrics(STOCK, AS_OF)['data']
                if name == 'sub_cent':
                    # Cent quantization alone would turn the 0.001 exact low into 0.00.
                    self.assertEqual(min(bar.low for bar in quantized_bars), 0)
                self.assertGreater(data['low_all_exact'], 0)
                self.assertGreater(data['low_all'], 0)
                self.assertAlmostEqual(data['low_all_exact'], expected_exact, places=12)
                self.assertAlmostEqual(data['low_all'], expected_low, places=12)
                self.assertEqual(data['reference_errors'], {})


class ProductionAndAnalysisConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'config').mkdir()
        (self.root / 'data/tdx_local/validation').mkdir(parents=True)
        original_root = market.ROOT
        self.config = json.loads((original_root / 'config/tdx_production.json').read_text())
        self.config.pop('canonical_database', None)
        self.config['canonical_valuation'] = False
        self.config['enabled'] = True
        (self.root / 'config/tdx_production.json').write_text(json.dumps(self.config))
        shutil.copyfile(original_root / self.config['calendar'], self.root / self.config['calendar'])

        self.db = self.root / self.config['official_database']

        self.root_patch = patch.object(market, 'ROOT', self.root)
        self.time_patch = patch.object(
            market, 'sh_now',
            return_value=datetime(2026, 1, 5, 18, tzinfo=ZoneInfo('Asia/Shanghai')),
        )
        self.root_patch.start()
        self.time_patch.start()
        self._install_fixture()

    def _install_fixture(self, bars=BARS, cash_per10=300):
        if self.db.exists():
            self.db.unlink()
        observation = self.root / self.config['observation_root']
        ledger = observation / 'observation.sqlite'
        if ledger.exists():
            ledger.unlink()
        store = ShadowStore(self.db)
        _seed_store(store, bars=bars, cash_per10=cash_per10)
        official_run = observation / 'runs/official-fixture'
        official_run.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(ledger)
        conn.execute('CREATE TABLE runs(output,target_date,channel,status,baseline,finished_at)')
        conn.execute(
            'INSERT INTO runs VALUES(?,?,?,?,?,?)',
            (str(official_run), AS_OF, 'official', 'passed', 0, '2026-01-05T18:00:00+08:00'),
        )
        conn.commit()
        conn.close()
        packages = [
            dict(source=row[0], key=row[1], sha256=row[2])
            for row in store.conn.execute('SELECT source,source_key,sha256 FROM imports')
        ]
        (official_run / 'source-report.json').write_text(json.dumps(
            dict(database_check='ok', packages=packages, failures=[], not_ready=[])
        ))
        store.close()
        market._reference.cache_clear()
        market._REF_CACHE_KEY = None
        market._REF_CACHE_DATA.clear()

    def tearDown(self):
        self.time_patch.stop()
        self.root_patch.stop()
        market._reference.cache_clear()
        market._REF_CACHE_KEY = None
        market._REF_CACHE_DATA.clear()
        self.tmp.cleanup()

    def _load_analysis_row(self, latest):
        @contextmanager
        def no_market():
            yield None

        with patch('web.backend.database.get_market_db', no_market), \
             patch.object(analysis, '_get_industry_base_map', return_value={}), \
             patch('web.backend.services.production_market.enabled', return_value=True), \
             patch('web.backend.services.holding_prices.live_prices',
                   return_value={STOCK: {'price': latest}}), \
             patch('web.backend.services.current_pb.financials', return_value={}):
            return analysis._load_market_data_from_db([STOCK], read_only=True).iloc[0]

    def test_production_and_analysis_agree_on_rise_from_all_low(self):
        production = market.reference_prices([STOCK], read_only=True)[STOCK]
        self.assertEqual(production['low_all'], 14)
        self.assertEqual(production['low_all_exact'], 14)
        self.assertGreater(production['low_all'], 0)
        self.assertEqual(production['rise_from_all_low_pct'], 607.14)

        row = self._load_analysis_row(99)

        self.assertEqual(row['low_all'], 14)
        self.assertEqual(row['low_all_exact'], 14)
        self.assertEqual(row['rise_from_all_low_pct'], production['rise_from_all_low_pct'])
        self.assertEqual(row['rise_from_all_low_pct'], 607.14)
        # Recent lows remain affine and unchanged across both modules.
        self.assertEqual(row['low_252d'], production['low_252d'])
        self.assertEqual(row['low_756d'], production['low_756d'])
        self.assertEqual(row['rise_from_1y_low_pct'], production['rise_from_1y_low_pct'])
        self.assertEqual(row['rise_from_3y_low_pct'], production['rise_from_3y_low_pct'])

    def test_fractional_and_sub_cent_lows_agree_across_production_and_analysis(self):
        from decimal import Decimal, localcontext
        for name, (bars, cash_per10, expected_exact, expected_low) in EDGE_CASES.items():
            with self.subTest(case=name):
                self._install_fixture(bars=bars, cash_per10=cash_per10)
                latest = bars[-1][1]
                production = market.reference_prices([STOCK], read_only=True)[STOCK]
                self.assertGreater(production['low_all'], 0)
                self.assertAlmostEqual(production['low_all_exact'], expected_exact, places=12)
                self.assertAlmostEqual(production['low_all'], expected_low, places=12)
                with localcontext() as ctx:
                    ctx.prec = 28
                    exact_rise = (Decimal(str(latest)) - Decimal(str(expected_exact))) * Decimal('100') / Decimal(str(expected_exact))
                expected_rise = round(float(exact_rise), 2)
                self.assertEqual(production['rise_from_all_low_pct'], expected_rise)

                row = self._load_analysis_row(latest)
                self.assertAlmostEqual(row['low_all_exact'], expected_exact, places=12)
                self.assertAlmostEqual(row['low_all'], expected_low, places=12)
                self.assertEqual(row['rise_from_all_low_pct'], production['rise_from_all_low_pct'])

    def test_analyze_holdings_preserves_sub_cent_positive_low_all(self):
        bars, cash_per10, expected_exact, expected_low = EDGE_CASES['sub_cent']
        self._install_fixture(bars=bars, cash_per10=cash_per10)
        latest = bars[-1][1]
        production = market.reference_prices([STOCK], read_only=True)[STOCK]

        from scripts.tests.test_accounts_db_performance import _init_user_db
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        _init_user_db(conn)
        conn.execute("INSERT INTO accounts(id,name,cash_balance) VALUES('edge','edge',0)")
        conn.execute(
            "INSERT INTO holdings(account_id,ts_code,name,quantity,cost_price,total_cost)"
            " VALUES('edge',?,'fixture',100,?,?)",
            (STOCK, latest, latest * 100),
        )
        conn.commit()

        @contextmanager
        def user_db():
            yield conn

        @contextmanager
        def no_market():
            yield None

        try:
            with patch('web.backend.database.get_db', user_db), \
                 patch('web.backend.database.get_market_db', no_market), \
                 patch.object(analysis, '_get_industry_base_map', return_value={}), \
                 patch('web.backend.services.production_market.cache_token', return_value=('tok',)), \
                 patch('web.backend.services.production_market.enabled', return_value=True), \
                 patch('web.backend.services.production_market.reference_prices',
                       return_value={STOCK: production}), \
                 patch('web.backend.services.holding_prices.live_prices',
                       return_value={STOCK: {'price': latest}}), \
                 patch('web.backend.services.current_pb.financials', return_value={}), \
                 patch('web.backend.services.current_pb.cache_token', return_value=('pb',)), \
                 patch('web.backend.services.current_pb.enabled', return_value=False):
                analysis._HOLDINGS_RESPONSE_CACHE.clear()
                result = analysis.analyze_holdings('edge')
            item = result['holdings'][0]
            self.assertGreater(item['low_all'], 0)
            self.assertAlmostEqual(item['low_all'], expected_low, places=12)
            self.assertEqual(item['rise_from_all_low_pct'], production['rise_from_all_low_pct'])
            self.assertAlmostEqual(item['rise_from_all_low_pct'], 999900.0, places=2)
            self.assertEqual(
                json.loads(json.dumps(result))['holdings'][0]['low_all'],
                expected_low,
            )
        finally:
            conn.close()
            analysis._HOLDINGS_RESPONSE_CACHE.clear()


if __name__ == '__main__':
    unittest.main()
