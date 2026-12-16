import unittest
from unittest.mock import patch

import pandas as pd
from kiteconnect import KiteConnect

from kite_analytics import (
    build_historic_dashboard_frames,
    format_price_ladder_summary_html,
    get_kite_historical_data,
    load_analytics_history,
)
from top_gainers_losers import (
    build_period_returns_summary,
    display_period_returns_summary,
)


class HistoricalDataTests(unittest.TestCase):
    def setUp(self):
        self.kite = KiteConnect(api_key="test")

    def test_daily_history_keeps_last_candle_per_date(self):
        candles = [
            {
                "date": "2026-01-02 00:00:00",
                "open": 10,
                "high": 12,
                "low": 9,
                "close": 11,
                "volume": 100,
            },
            {
                "date": "2026-01-02 15:30:00",
                "open": 11,
                "high": 13,
                "low": 10,
                "close": 12,
                "volume": 200,
            },
            {
                "date": "2026-01-05 00:00:00",
                "open": 12,
                "high": 14,
                "low": 11,
                "close": 13,
                "volume": 300,
            },
        ]
        with patch.object(self.kite, "historical_data", return_value=candles):
            history = get_kite_historical_data(
                self.kite,
                123,
                "day",
                "2026-01-01 00:00:00",
                "2026-01-06 23:59:59",
            )

        self.assertEqual(len(history), 2)
        self.assertEqual(history.index.normalize().nunique(), 2)
        self.assertEqual(history.iloc[0]["Close"], 12)
        self.assertEqual(history.iloc[0]["Volume"], 200)

    def test_intraday_history_keeps_distinct_times_on_same_date(self):
        candles = [
            {
                "date": "2026-01-02 09:15:00",
                "open": 10,
                "high": 12,
                "low": 9,
                "close": 11,
                "volume": 100,
            },
            {
                "date": "2026-01-02 09:16:00",
                "open": 11,
                "high": 13,
                "low": 10,
                "close": 12,
                "volume": 200,
            },
        ]
        with patch.object(self.kite, "historical_data", return_value=candles):
            history = get_kite_historical_data(
                self.kite,
                123,
                "minute",
                "2026-01-02 09:15:00",
                "2026-01-02 09:16:00",
            )

        self.assertEqual(len(history), 2)
        self.assertEqual(history.index.normalize().nunique(), 1)

    def test_analytics_history_fetches_at_most_two_thousand_days(self):
        load_analytics_history.clear()
        try:
            with patch(
                "kite_analytics.get_kite_historical_data",
                return_value=pd.DataFrame(),
            ) as get_historical_data:
                load_analytics_history(self.kite, 123, "2026-01-02")

            get_historical_data.assert_called_once()
            end_date = pd.Timestamp("2026-01-02")
            self.assertEqual(
                get_historical_data.call_args.kwargs["from_date"],
                (end_date - pd.Timedelta(days=1999)).to_pydatetime(),
            )
            self.assertEqual(
                get_historical_data.call_args.kwargs["to_date"],
                pd.Timestamp("2026-01-02 23:59:59").to_pydatetime(),
            )
            requested_interval = (
                get_historical_data.call_args.kwargs["to_date"]
                - get_historical_data.call_args.kwargs["from_date"]
            )
            self.assertLess(requested_interval, pd.Timedelta(days=2000))
        finally:
            load_analytics_history.clear()

    def test_dashboard_returns_use_cached_history_and_live_ltp(self):
        history = pd.DataFrame(
            {
                "Open": [100.0, 110.0],
                "High": [101.0, 111.0],
                "Low": [99.0, 109.0],
                "Close": [100.0, 110.0],
            },
            index=pd.to_datetime(["2025-12-29", "2026-01-05"]),
        )
        with patch("kite_analytics.load_analytics_history", return_value=history):
            returns_df, _, failed_symbols, _ = build_historic_dashboard_frames(
                self.kite,
                [{"Ticker": "RELIANCE", "instrument_token": 123}],
                "2026-01-05",
                live_ltp_by_symbol={"RELIANCE": 121.0},
                include_close_prices=False,
                include_ladders=False,
            )

        self.assertEqual(failed_symbols, [])
        self.assertEqual(returns_df.loc[0, "1W Return %"], 21.0)

    def test_period_returns_summary_ranks_top_five_gainers_and_losers(self):
        returns_df = pd.DataFrame(
            {
                "Ticker": ["a", "b", "c", "d", "e", "f", "g"],
                "1W Return %": [8, 6, 4, 2, 1, -3, -7],
            }
        )

        summary = build_period_returns_summary(returns_df)
        gainers = summary[summary["Metric"].eq("Gainers")]
        losers = summary[summary["Metric"].eq("Losers")]

        self.assertEqual(gainers["Ticker"].tolist(), ["A", "B", "C", "D", "E"])
        self.assertEqual(losers["Ticker"].tolist(), ["G", "F"])
        self.assertTrue(summary["Period"].eq("1W").all())

    def test_period_returns_renderer_outputs_all_six_period_cards(self):
        returns_df = pd.DataFrame(
            {
                "Ticker": ["GAINER", "LOSER"],
                "1W Return %": [1.0, -1.0],
                "1M Return %": [1.0, -1.0],
                "3M Return %": [1.0, -1.0],
                "6M Return %": [1.0, -1.0],
                "1Y Return %": [1.0, -1.0],
                "YTD Return %": [1.0, -1.0],
            }
        )
        with patch("top_gainers_losers.st.markdown") as markdown:
            display_period_returns_summary(returns_df)

        rendered_html = markdown.call_args_list[-1].args[0]
        self.assertEqual(rendered_html.count("class='tgl-card'"), 6)
        self.assertIn("1W", rendered_html)
        self.assertIn("YTD", rendered_html)
        self.assertIn("Top 5 gainers", rendered_html)
        self.assertIn("Top 5 losers", rendered_html)

    def test_price_ladder_summary_lists_index_names_beside_each_range(self):
        dashboard = pd.DataFrame(
            {
                "NIFTY AUTO": ["Rng:80%"],
                "NIFTY IT": ["Rng:76%"],
                "NIFTY METAL": ["Rng:60%"],
                "NIFTY INFRA": ["Rng:51%"],
                "RELIANCE": ["Rng:40%"],
            }
        )

        summary = format_price_ladder_summary_html(
            dashboard,
            index_symbols={"NIFTY AUTO", "NIFTY IT", "NIFTY METAL", "NIFTY INFRA"},
            show_positions=True,
        )

        self.assertIn("RANGE &gt;= 75 <span style='font-size:0.72rem;font-weight:500;color:white;'>", summary)
        self.assertIn("NIFTY AUTO, NIFTY IT</span>", summary)
        self.assertIn("RANGE &gt;= 50 and &lt; 75 <span", summary)
        self.assertIn("NIFTY METAL, NIFTY INFRA</span>", summary)
        self.assertIn("RANGE &gt;= 25 and &lt; 50</div>", summary)

    def test_price_ladder_summary_displays_loaded_returns_below_position_chart(self):
        dashboard = pd.DataFrame(
            {"RELIANCE": ["Rng:50% [100]", "Position: LTP 100 | EMA20 +10.0% 90"]}
        )
        returns_df = pd.DataFrame(
            [
                {
                    "Ticker": " reliance ",
                    "1W Return %": 4.56,
                    "1M Return %": -2.0,
                    "3M Return %": None,
                    "6M Return %": 0.0,
                    "1Y Return %": 8.25,
                    "YTD Return %": 1.12,
                }
            ]
        )

        summary = format_price_ladder_summary_html(
            dashboard,
            returns_df=returns_df,
            show_positions=True,
        )

        self.assertIn("data-position-chart='true'", summary)
        self.assertIn("data-position-returns='true'", summary)
        self.assertLess(summary.index("data-position-chart='true'"), summary.index("data-position-returns='true'"))
        self.assertIn("1W <span", summary)
        self.assertIn("+4.6%", summary)
        self.assertIn("-2.0%", summary)
        self.assertIn("6M <span", summary)
        self.assertIn("+0.0%", summary)
        self.assertIn("YTD <span", summary)

    def test_price_ladder_summary_colors_review_date_by_review_status(self):
        dashboard = pd.DataFrame({"RELIANCE": ["Rng:40%"]})

        summary = format_price_ladder_summary_html(
            dashboard,
            notes_by_symbol={"RELIANCE": ["Reviewed: 2026-11-26"]},
            review_status_by_symbol={"RELIANCE": "fresh"},
            show_positions=True,
        )

        self.assertIn(
            "Reviewed: <span style='color:#22c55e;'>2026-11-26</span>",
            summary,
        )


if __name__ == "__main__":
    unittest.main()
