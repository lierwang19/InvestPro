from pathlib import Path
import tempfile
import unittest

from scripts.etl.tdx_sync.repository import LocalRepository
from scripts.etl.tdx_sync.shadow import ShadowStore
from web.backend.services.local_market import LocalMarketAdapter


class AdapterTests(unittest.TestCase):
    def _reference(self, category):
        with tempfile.TemporaryDirectory() as directory:
            database=Path(directory)/'official.sqlite'
            store=ShadowStore(database)
            for day,close in (('2005-01-05',2),('2006-01-05',3),('2024-01-05',10),('2026-01-05',9)):
                store.replace('daily',day,day,[dict(ts_code='600000.SH',trade_date=day,open=close,high=close,low=close,close=close,volume=100,amount=1000,status='traded')],dict(trade_date=day))
            store.replace('gbbq','current','event',[dict(ts_code='600000.SH',event_date='2006-01-05',category=category,value1=0,value2=0,value3=0,value4=0)],{})
            store.close()
            with LocalRepository(database) as repo:
                return LocalMarketAdapter(repo).reference_metrics('600000.SH','20260105')['data']

    def test_old_special_action_does_not_erase_recent_lows(self):
        for category in (11,15):
            with self.subTest(category=category):
                data=self._reference(category)
                self.assertEqual(data['low_252d'],9)
                self.assertEqual(data['low_756d'],9)
                self.assertIsNone(data['low_all'])
                self.assertIsNone(data['low_all_exact'])
                self.assertEqual(set(data['reference_errors']),{'low_all'})
                self.assertIn('2006-01-05',data['reference_errors']['low_all'])

    def test_quarantined_old_event_and_invalid_old_bar_salvage_recent_lows(self):
        # 1. Quarantined old corporate action (problem=True in 2006)
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'official.sqlite'
            store = ShadowStore(database)
            for day, close in (('2005-01-05', 2), ('2006-01-05', 3), ('2024-01-05', 10), ('2026-01-05', 9)):
                store.replace('daily', day, day, [dict(
                    ts_code='600000.SH', trade_date=day,
                    open=close, high=close, low=close, close=close,
                    volume=100, amount=1000, status='traded',
                )], dict(trade_date=day))
            store.replace('gbbq', 'current', 'event', [dict(
                ts_code='600000.SH', event_date='2006-01-05',
                category=1, value1=10, value2=0, value3=0, value4=0,
                problem='bad historical event',
            )], {})
            store.close()
            with LocalRepository(database) as repo:
                data = LocalMarketAdapter(repo).reference_metrics('600000.SH', '20260105')['data']
                self.assertEqual(data['low_252d'], 9)
                self.assertEqual(data['low_756d'], 9)
                self.assertIsNone(data['low_all'])
                self.assertIsNone(data['low_all_exact'])
                self.assertEqual(set(data['reference_errors']), {'low_all'})

        # 2. Invalid old raw OHLC bar (low > high in 2005)
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'official.sqlite'
            store = ShadowStore(database)
            bars = [
                ('2005-01-05', 5, 4, 6, 5),  # invalid: low > high
                ('2024-01-05', 10, 10, 10, 10),
                ('2026-01-05', 9, 9, 9, 9),
            ]
            for day, o, h, l, c in bars:
                store.replace('daily', day, day, [dict(
                    ts_code='600000.SH', trade_date=day,
                    open=o, high=h, low=l, close=c,
                    volume=100, amount=1000, status='traded',
                )], dict(trade_date=day))
            store.close()
            with LocalRepository(database) as repo:
                data = LocalMarketAdapter(repo).reference_metrics('600000.SH', '20260105')['data']
                self.assertEqual(data['low_252d'], 9)
                self.assertEqual(data['low_756d'], 9)
                self.assertIsNone(data['low_all'])
                self.assertIsNone(data['low_all_exact'])
                self.assertEqual(set(data['reference_errors']), {'low_all'})

    def test_category12_non_tradable_shrink_is_noop_for_lows(self):
        data=self._reference(12)
        self.assertEqual(data['low_252d'],9)
        self.assertEqual(data['low_756d'],9)
        self.assertEqual(data['low_all'],2)
        self.assertEqual(data['low_all_exact'],2)
        self.assertEqual(data['reference_errors'],{})

    def test_existing_chart_contract_and_explicit_basis(self):
        with tempfile.TemporaryDirectory() as directory:
            database=Path(directory)/'official.sqlite'
            store=ShadowStore(database)
            for day,close in (('2026-01-05',10),('2026-01-07',9)):
                store.replace('daily',day,day,[dict(ts_code='600000.SH',trade_date=day,open=close,high=close,low=close,close=close,volume=100,amount=1000,status='traded')],dict(trade_date=day))
            store.replace('gbbq','current','event',[dict(ts_code='600000.SH',event_date='2026-01-07',category=1,value1=10,value2=0,value3=0,value4=0)],{})
            store.close()
            with LocalRepository(database) as repo:
                adapter=LocalMarketAdapter(repo)
                raw=adapter.kline(' 600000.sh ','20260107',2,price_basis='raw')
                adjusted=adapter.kline('600000.SH','20260107',2,price_basis='qfq_affine')
                self.assertEqual([r['close'] for r in raw['data']],[10,9])
                self.assertEqual([r['close'] for r in adjusted['data']],[9,9])
                metrics=adapter.reference_metrics('600000.SH','20260107')
                self.assertEqual(metrics['data']['latest'],9)
                self.assertEqual(metrics['data']['prev_close_raw'],10)
                self.assertEqual(metrics['data']['pct_chg'],0)
                self.assertEqual(metrics['data']['low_252d'],9)
                self.assertEqual(metrics['metadata']['latest_basis'],'raw_close')
                self.assertEqual(metrics['metadata']['low_basis'],'qfq_affine')
                self.assertEqual(metrics['metadata']['low_all_basis'],'qfq_ratio')
                self.assertEqual(set(raw['data'][0]),{'date','open','high','low','close','volume'})
                self.assertEqual(adapter.kline('600000.SH','20260107',1,price_basis='raw')['count'],1)
                self.assertEqual(adapter.kline('600000.SH','20260106',1,price_basis='raw')['metadata']['latest_trade_date'],'2026-01-05')
                valuation=adapter.valuation('600000.SH','20260107',2)
                self.assertEqual(valuation['status'],'warning')
                self.assertEqual([r['close'] for r in valuation['data']],[10,9])
                self.assertTrue(all(r['pe'] is None for r in valuation['data']))
                with self.assertRaises(ValueError):adapter.kline('600000.SH','20260107',-1,price_basis='raw')
                with self.assertRaises(ValueError):adapter.kline('600000.SH','20260107',price_basis='qfq')
                with self.assertRaises(ValueError):adapter.kline('00700.HK','20260107',price_basis='raw')
                with self.assertRaises(TypeError):adapter.kline('600000.SH','20260107')

    def test_reference_metrics_fast_path_matches_naive_forward_adjust(self):
        from decimal import Decimal, localcontext
        from scripts.etl.tdx_sync.adjust_prices import rounded_price

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'official.sqlite'
            store = ShadowStore(database)
            # Multi-year series with high cumulative cash dividends, bonus shares, suspension gap, and cat 12 noop.
            bars = [
                ('2020-01-02', 20.0, 21.0, 19.5, 20.5),
                ('2021-06-10', 18.0, 18.5, 17.2, 18.0),
                ('2022-06-10', 15.0, 16.0, 14.3, 15.2),
                ('2023-06-10', 14.0, 14.5, 12.8, 13.5),
                ('2024-06-10', 13.0, 13.8, 12.1, 13.2),
                ('2025-06-10', 12.5, 13.4, 11.7, 12.9),
                ('2026-01-05', 14.0, 14.4, 13.6, 14.1),
                ('2026-01-06', 14.1, 14.8, 13.9, 14.5),
            ]
            for day, o, h, l, c in bars:
                store.replace('daily', day, day, [dict(
                    ts_code='600000.SH', trade_date=day,
                    open=o, high=h, low=l, close=c,
                    volume=1000, amount=10000, status='traded',
                )], dict(trade_date=day))
            # Two chained events inside one suspension gap + cat 12 noop + regular dividend.
            store.replace('gbbq', 'current', 'ev1', [dict(ts_code='600000.SH', event_date='2021-06-01', category=1, value1=30, value2=0, value3=0, value4=0)], {})
            store.replace('gbbq', 'current', 'ev2', [dict(ts_code='600000.SH', event_date='2021-06-05', category=1, value1=10, value2=0, value3=5, value4=0)], {})
            store.replace('gbbq', 'current', 'ev3', [dict(ts_code='600000.SH', event_date='2023-06-01', category=12, value1=0, value2=0, value3=0, value4=0)], {})
            store.replace('gbbq', 'current', 'ev4', [dict(ts_code='600000.SH', event_date='2025-06-01', category=1, value1=8, value2=0, value3=0, value4=0)], {})
            store.close()

            with LocalRepository(database) as repo:
                adapter = LocalMarketAdapter(repo)
                fast = adapter.reference_metrics('600000.SH', '20260106')['data']
                affine_bars = repo.adjusted('600000.SH', '19900101', '20260106', mode='affine')['bars']
                ratio_bars = repo.adjusted('600000.SH', '19900101', '20260106', mode='ratio')['bars']

                naive_1y = float(rounded_price(min(b.low for b in affine_bars if b.raw.date >= 20250107)))
                naive_3y = float(rounded_price(min(b.low for b in affine_bars if b.raw.date >= 20230107)))
                with localcontext() as ctx:
                    ctx.prec = 28
                    naive_all_exact_dec = min(b.raw.low * b.multiplier + b.offset for b in ratio_bars)
                naive_all = float(rounded_price(naive_all_exact_dec))
                naive_pct = float((affine_bars[-1].close / affine_bars[-2].close - 1) * 100)

                self.assertEqual(fast['low_252d'], naive_1y)
                self.assertEqual(fast['low_756d'], naive_3y)
                self.assertEqual(fast['low_all'], naive_all)
                self.assertAlmostEqual(fast['low_all_exact'], float(naive_all_exact_dec), places=12)
                self.assertAlmostEqual(fast['pct_chg'], naive_pct, places=12)
                self.assertEqual(fast['reference_errors'], {})
