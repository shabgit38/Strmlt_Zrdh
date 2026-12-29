import json
import unittest
from contextlib import nullcontext
from datetime import date
from unittest.mock import patch

import pandas as pd

import getHldgBrk


class HoldingsBreakdownOrderTests(unittest.TestCase):
    def test_exited_index_sync_adds_only_fully_exited_summaries(self):
        class FakeResponse:
            def __init__(self, body=b""):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return self.body

        exited_rows = pd.DataFrame(
            [
                {
                    "row_type": "SUMMARY",
                    "symbol": "FULL",
                    "holding_status": "Exited",
                    "total_qty": 0,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "PARTIAL",
                    "holding_status": "Exited",
                    "total_qty": 0,
                },
                {
                    "row_type": "SUMMARY",
                    "symbol": "REOPENED",
                    "holding_status": "Exited",
                    "total_qty": 4,
                },
            ]
        )

        with (
            patch.object(
                getHldgBrk,
                "_get_supabase_indices_config",
                return_value=("https://supabase.example", "key", "indices"),
            ),
            patch.object(
                getHldgBrk,
                "load_exited_holdings_breakdown_from_supabase",
                return_value=exited_rows,
            ),
            patch.object(
                getHldgBrk,
                "urlopen",
                side_effect=[
                    FakeResponse(b'[{"Index":"Exited Holdings","Constituents":"OLD, old"}]'),
                    FakeResponse(),
                ],
            ) as urlopen,
        ):
            getHldgBrk.sync_exited_holdings_index()

        written_request = urlopen.call_args_list[1].args[0]
        payload = json.loads(written_request.data)
        self.assertEqual(payload["Constituents"], "FULL, OLD")

    def test_active_breakdown_shows_batches_oldest_first_without_exited_batches(self):
        breakdown_df = pd.DataFrame(
            [
                {
                    "row_type": "SUMMARY",
                    "symbol": "ABC",
                    "id": 10,
                    "total_qty": 3,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "id": 12,
                    "trade_date": "2026-09-10",
                    "batch_qty": 2,
                    "batch_price": 12.0,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "id": 11,
                    "trade_date": "2026-09-01",
                    "batch_qty": 1,
                    "batch_price": 10.0,
                    "holding_status": "Exited",
                    "exit_qty": 1,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "id": 13,
                    "trade_date": "2026-09-05",
                    "batch_qty": 1,
                    "batch_price": 11.0,
                },
            ]
        )
        active_df = getHldgBrk._active_breakdown_df(breakdown_df)

        with (
            patch.object(getHldgBrk.st, "expander", return_value=nullcontext()),
            patch.object(getHldgBrk.st, "dataframe") as display_dataframe,
            patch.object(getHldgBrk, "_summary_display_df", return_value=pd.DataFrame()),
            patch.object(getHldgBrk, "_summary_column_config", return_value={}),
            patch.object(getHldgBrk, "_style_pnl_columns", side_effect=lambda frame: frame),
        ):
            getHldgBrk.display_holdings_breakdown_preview(active_df)

        displayed_batches = display_dataframe.call_args_list[1].args[0]
        self.assertEqual(
            displayed_batches["Date"].tolist(),
            ["2026-09-05", "2026-09-10"],
        )

    def test_active_breakdown_matches_batch_to_summary_by_isin(self):
        breakdown_df = pd.DataFrame(
            [
                {
                    "row_type": "SUMMARY",
                    "symbol": "SGBMAY29I",
                    "isin": "IN000SGB",
                    "total_qty": 3,
                    "id": 10,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "SGBMAY29I-GB",
                    "isin": "IN000SGB",
                    "batch_qty": 3,
                    "id": 11,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "OTHER",
                    "isin": "IN000OTHER",
                    "batch_qty": 1,
                    "id": 12,
                },
            ]
        )

        active_df = getHldgBrk._active_breakdown_df(breakdown_df)

        self.assertEqual(active_df["id"].tolist(), [10, 11])

    def test_full_batch_exit_marks_summary_exited(self):
        summary = pd.Series({"id": 10, "symbol": "ABC", "ltp": 12.5})
        holdings_df = pd.DataFrame(
            [
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "batch_qty": 5,
                    "batch_price": 10.0,
                    "holding_status": "Exited",
                    "exit_qty": 5,
                }
            ]
        )

        with (
            patch.object(getHldgBrk, "load_holdings_breakdown_from_supabase", return_value=holdings_df),
            patch.object(getHldgBrk, "update_holdings_breakdown_row") as update_row,
        ):
            getHldgBrk._recalculate_summary_from_supabase_batches(summary, {})

        record = update_row.call_args.args[1]
        self.assertEqual(record["total_qty"], 0)
        self.assertEqual(record["holding_status"], "Exited")

    def test_partial_batch_exit_clears_summary_exited_status(self):
        summary = pd.Series(
            {"id": 10, "symbol": "ABC", "ltp": 12.5, "holding_status": "Exited"}
        )
        holdings_df = pd.DataFrame(
            [
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "batch_qty": 3,
                    "batch_price": 10.0,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "batch_qty": 2,
                    "batch_price": 10.0,
                    "holding_status": "Exited",
                    "exit_qty": 2,
                },
            ]
        )

        with (
            patch.object(getHldgBrk, "load_holdings_breakdown_from_supabase", return_value=holdings_df),
            patch.object(getHldgBrk, "update_holdings_breakdown_row") as update_row,
        ):
            getHldgBrk._recalculate_summary_from_supabase_batches(summary, {})

        record = update_row.call_args.args[1]
        self.assertEqual(record["total_qty"], 3)
        self.assertIsNone(record["holding_status"])

    def test_sell_order_suggestion_uses_event_trade_date_for_exit(self):
        today = date.today()
        timestamp = f"{today.isoformat()} 10:00:00"
        symbol_df = pd.DataFrame(
            [
                {"row_type": "SUMMARY", "symbol": "ABC"},
                {
                    "row_type": "BATCH",
                    "symbol": "ABC",
                    "id": 1,
                    "batch_qty": 5,
                    "batch_price": 10.0,
                    "trade_date": today.isoformat(),
                },
            ]
        )
        order = {
            "status": "COMPLETE",
            "order_id": "order-1",
            "tradingsymbol": "ABC",
            "filled_quantity": 2,
            "average_price": 12.5,
            "order_timestamp": timestamp,
            "transaction_type": "SELL",
            "product": "CNC",
            "exchange": "NSE",
        }

        suggestions = getHldgBrk.build_holdings_breakdown_order_suggestions(
            [order],
            symbol_df,
        )
        self.assertEqual(len(suggestions), 1)
        self.assertEqual(suggestions.loc[0, "Symbol"], "ABC")
        self.assertEqual(suggestions.loc[0, "Exit Date"], today)
        self.assertEqual(suggestions.loc[0, "Exit Qty"], 2)
        self.assertEqual(suggestions.loc[0, "Exit Price"], 12.5)
        self.assertEqual(suggestions.loc[0, "Source Order ID"], "order-1")

        with (
            patch.object(getHldgBrk.st, "session_state", {}),
            patch.object(
                getHldgBrk,
                "load_holdings_breakdown_for_symbols",
                return_value=symbol_df,
            ),
            patch.object(getHldgBrk, "_apply_batch_exit") as apply_batch_exit,
            patch.object(getHldgBrk, "_recalculate_or_create_holdings_summary"),
            patch.object(getHldgBrk, "sync_exited_holdings_index"),
        ):
            affected_symbols = getHldgBrk._save_holdings_breakdown_entries(
                suggestions,
                {},
            )

        self.assertEqual(affected_symbols, ["ABC"])
        apply_batch_exit.assert_called_once()
        self.assertEqual(apply_batch_exit.call_args.kwargs["exit_date"], today)

    def test_reconciliation_includes_mtf_quantity_and_avoids_false_discrepancy(self):
        holdings_df = pd.DataFrame(
            [
                {
                    "tradingsymbol": "TATASTEEL",
                    "isin": "INE081A01020",
                    "quantity": 100,
                    "t1_quantity": 10,
                    "average_price": 150.0,
                    "mtf": {"quantity": 40, "average_price": 155.0},
                }
            ]
        )
        breakdown_df = pd.DataFrame(
            [
                {
                    "row_type": "SUMMARY",
                    "symbol": "TATASTEEL",
                    "isin": "INE081A01020",
                    "total_qty": 150,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "TATASTEEL",
                    "isin": "INE081A01020",
                    "id": 1,
                    "batch_qty": 110,
                    "batch_price": 150.0,
                },
                {
                    "row_type": "BATCH",
                    "symbol": "TATASTEEL",
                    "isin": "INE081A01020",
                    "id": 2,
                    "trade_type": "MTF",
                    "batch_qty": 40,
                    "batch_price": 155.0,
                },
            ]
        )

        suggestions = getHldgBrk.build_holdings_breakdown_reconciliation_suggestions(
            holdings_df,
            breakdown_df,
        )
        self.assertTrue(suggestions.empty)

    def test_reconciliation_suggests_buy_and_sell_without_double_counting_pending_sell(self):
        today = date.today()
        holdings_df = pd.DataFrame(
            [
                {
                    "tradingsymbol": "BUYME",
                    "isin": "INE001",
                    "quantity": 15,
                    "t1_quantity": 0,
                    "average_price": 200.0,
                },
                {
                    "tradingsymbol": "MTFONLY",
                    "isin": "INE002",
                    "quantity": 0,
                    "t1_quantity": 0,
                    "average_price": 0.0,
                    "mtf": {"quantity": 5, "average_price": 300.0},
                },
                {
                    "tradingsymbol": "SELLME",
                    "isin": "INE003",
                    "quantity": 6,
                    "t1_quantity": 0,
                    "average_price": 100.0,
                },
                {
                    "tradingsymbol": "PENDSELL",
                    "isin": "INE004",
                    "quantity": 8,
                    "t1_quantity": 0,
                    "average_price": 50.0,
                },
            ]
        )
        breakdown_df = pd.DataFrame(
            [
                {"row_type": "SUMMARY", "symbol": "BUYME", "isin": "INE001", "total_qty": 10},
                {"row_type": "BATCH", "symbol": "BUYME", "isin": "INE001", "id": 1, "batch_qty": 10, "batch_price": 190.0},
                {"row_type": "SUMMARY", "symbol": "SELLME", "isin": "INE003", "total_qty": 10},
                {"row_type": "BATCH", "symbol": "SELLME", "isin": "INE003", "id": 2, "batch_qty": 10, "batch_price": 90.0, "trade_date": today.isoformat()},
                {"row_type": "SUMMARY", "symbol": "PENDSELL", "isin": "INE004", "total_qty": 10},
                {"row_type": "BATCH", "symbol": "PENDSELL", "isin": "INE004", "id": 3, "batch_qty": 10, "batch_price": 45.0, "trade_date": today.isoformat()},
            ]
        )
        pending_sells = pd.DataFrame(
            [
                {
                    "Symbol": "PENDSELL",
                    "Exit?": True,
                    "Exit Qty": 2,
                    "Exit Price": 60.0,
                    "Exit Date": today,
                    "Source Order ID": "ord-9",
                    getHldgBrk.BREAKDOWN_BATCH_ID_COLUMN: "3",
                }
            ]
        )

        suggestions = getHldgBrk.build_holdings_breakdown_reconciliation_suggestions(
            holdings_df,
            breakdown_df,
            sell_order_suggestions=pending_sells,
        )

        by_symbol = {row["Symbol"]: row for _, row in suggestions.iterrows()}
        self.assertEqual(set(by_symbol), {"BUYME", "MTFONLY", "SELLME"})
        self.assertEqual(by_symbol["BUYME"]["Qty"], 5)
        self.assertEqual(by_symbol["BUYME"]["Price"], 220.0)
        self.assertFalse(by_symbol["BUYME"]["Exit?"])
        self.assertEqual(by_symbol["MTFONLY"]["Qty"], 5)
        self.assertEqual(by_symbol["MTFONLY"]["Price"], 300.0)
        self.assertTrue(by_symbol["MTFONLY"]["MTF?"])
        self.assertEqual(by_symbol["SELLME"]["Exit Qty"], 4)
        self.assertTrue(by_symbol["SELLME"]["Exit?"])


class FakeBreakdownTable:
    """In-memory replacement for the Supabase holdings breakdown table."""

    def __init__(self, rows):
        self.rows = [dict(row, id=index + 1) for index, row in enumerate(rows)]
        self.writes = 0

    def load(self, symbols=None):
        return pd.DataFrame(
            [row for row in self.rows if symbols is None or row["symbol"] in symbols]
        )

    def insert(self, record):
        self.writes += 1
        self.rows.append(dict(record, id=max((row["id"] for row in self.rows), default=0) + 1))

    def update(self, row_id, record):
        self.writes += 1
        next(row for row in self.rows if row["id"] == row_id).update(record)

    def delete(self, row_id):
        self.writes += 1
        self.rows = [row for row in self.rows if row["id"] != row_id]

    def sync(self, orders):
        return self.run(getHldgBrk.update_holdings_breakdown_from_orders, orders)

    def run(self, function, *args, **kwargs):
        with (
            patch.object(getHldgBrk, "load_holdings_breakdown_from_supabase", self.load),
            patch.object(getHldgBrk, "load_holdings_breakdown_for_symbols", self.load),
            patch.object(getHldgBrk, "insert_holdings_breakdown_row", self.insert),
            patch.object(getHldgBrk, "update_holdings_breakdown_row", self.update),
            patch.object(getHldgBrk, "delete_holdings_breakdown_row", self.delete),
            patch.object(getHldgBrk, "sync_exited_holdings_index", return_value=0),
        ):
            return function(*args, **kwargs)

    def summary(self, symbol):
        return next(
            row for row in self.rows if row["symbol"] == symbol and row["row_type"] == "SUMMARY"
        )

    def exits(self):
        return [
            (row["batch_price"], row["exit_qty"], row["exit_price"])
            for row in self.rows
            if row["row_type"] == "BATCH" and row.get("holding_status") == "Exited"
        ]


def make_order(order_id, side, quantity, price, *, symbol="ABC", product="CNC", exchange="NSE"):
    return {
        "order_id": order_id,
        "tradingsymbol": symbol,
        "transaction_type": side,
        "filled_quantity": quantity,
        "average_price": price,
        "product": product,
        "exchange": exchange,
        "status": "COMPLETE",
        "order_timestamp": f"{date.today().isoformat()} 10:00:0{order_id[-1]}",
    }


def summary_row(quantity, **extra):
    return {"row_type": "SUMMARY", "symbol": "ABC", "total_qty": quantity, "buy_avg": 100.0, **extra}


def batch_row(quantity, price, trade_date="2026-01-01", **extra):
    return {
        "row_type": "BATCH",
        "symbol": "ABC",
        "batch_qty": quantity,
        "batch_price": price,
        "trade_date": trade_date,
        **extra,
    }


class TodayOrderSyncTests(unittest.TestCase):
    def test_buy_and_fifo_sell_are_saved_once(self):
        table = FakeBreakdownTable(
            [summary_row(10), batch_row(5, 90.0, "2026-02-01"), batch_row(5, 100.0, "2026-01-01")]
        )
        orders = [make_order("o2", "SELL", 7, 120.0), make_order("o1", "BUY", 3, 110.0)]

        self.assertEqual(table.sync(orders), (["ABC"], []))
        self.assertEqual(table.exits(), [(100.0, 5, 120.0)])
        self.assertEqual(table.summary("ABC")["total_qty"], 6)
        self.assertEqual(table.summary("ABC")["buy_avg"], 100.0)  # (3*90 + 3*110) / 6

        writes = table.writes
        self.assertEqual(table.sync(orders), ([], []))
        self.assertEqual(table.writes, writes)
        self.assertTrue(
            getHldgBrk.build_holdings_breakdown_order_suggestions(orders, table.load()).empty
        )
        self.assertEqual(
            {getHldgBrk.order_breakdown_status(order, table.load()) for order in orders}, {"Saved"}
        )
        changes = getHldgBrk.build_today_breakdown_changes(orders, table.load())
        self.assertEqual(changes["Change"].tolist(), ["Batch added", "Batch reduced", "Batch exited"])
        self.assertEqual(changes["P&L"].tolist()[1:], [60.0, 100.0])

    def test_batch_is_exited_only_after_its_last_share_is_sold(self):
        table = FakeBreakdownTable([summary_row(10), batch_row(10, 100.0)])
        first, second = make_order("o1", "SELL", 4, 120.0), make_order("o2", "SELL", 6, 130.0)
        table.sync([first])
        self.assertEqual(len(table.rows), 2)
        self.assertEqual(table.exits(), [])
        self.assertEqual(table.summary("ABC")["total_qty"], 6)

        table.sync([first, second])
        self.assertEqual(len(table.rows), 2)
        self.assertEqual(table.exits(), [(100.0, 6, 130.0)])
        self.assertEqual(table.summary("ABC")["holding_status"], "Exited")
        changes = getHldgBrk.build_today_breakdown_changes([first, second], table.load())
        self.assertEqual(changes["Change"].tolist(), ["Batch reduced", "Batch exited"])
        self.assertEqual(changes["P&L"].tolist(), [80.0, 180.0])

        writes = table.writes
        table.sync([first, second])
        self.assertEqual(table.writes, writes)

    def test_next_sync_repairs_summary_left_stale_by_a_failed_save(self):
        for side, total_qty, buy_avg in (("SELL", 6, 100.0), ("BUY", 14, 102.86)):
            with self.subTest(side):
                table = FakeBreakdownTable([summary_row(10), batch_row(10, 100.0)])
                orders = [make_order("o1", side, 4, 110.0)]
                target = (
                    "_recalculate_or_create_holdings_summary"
                    if side == "SELL"
                    else "_recalculate_summary_from_supabase_batches"
                )
                with patch.object(getHldgBrk, target, side_effect=RuntimeError("offline")):
                    _, notices = table.sync(orders)
                self.assertIn("offline", notices[0])
                self.assertEqual(table.summary("ABC")["total_qty"], 10)

                self.assertEqual(table.sync(orders), (["ABC"], []))
                self.assertEqual(table.summary("ABC")["total_qty"], total_qty)
                self.assertAlmostEqual(table.summary("ABC")["buy_avg"], buy_avg, places=2)

    def test_exits_saved_in_the_old_format_are_not_repeated(self):
        table = FakeBreakdownTable(
            [
                summary_row(6),
                batch_row(6, 100.0),
                batch_row(4, 100.0, holding_status="Exited", exit_qty=4, source_order_ids="o1"),
            ]
        )
        self.assertEqual(table.sync([make_order("o1", "SELL", 4, 120.0)]), ([], []))
        self.assertEqual(table.writes, 0)

    def test_intraday_cnc_round_trip_is_recorded_as_exited(self):
        table = FakeBreakdownTable([])
        orders = [make_order("o1", "BUY", 5, 100.0), make_order("o2", "SELL", 5, 104.0)]
        table.sync(orders)
        self.assertEqual(table.exits(), [(100.0, 5, 104.0)])
        self.assertEqual(table.summary("ABC")["holding_status"], "Exited")
        changes = getHldgBrk.build_today_breakdown_changes(orders, table.load())
        self.assertEqual(changes["Qty"].tolist(), [5, 5])

    def test_non_holding_orders_are_ignored(self):
        table = FakeBreakdownTable([])
        orders = [
            make_order("o1", "BUY", 5, 100.0, product="MIS"),
            make_order("o2", "BUY", 75, 100.0, product="NRML", exchange="NFO"),
        ]
        self.assertEqual(table.sync(orders), ([], []))
        self.assertEqual(table.rows, [])

    def test_unmatched_sell_is_left_for_review(self):
        table = FakeBreakdownTable([summary_row(3), batch_row(3, 100.0)])
        affected, notices = table.sync([make_order("o1", "SELL", 5, 120.0)])
        self.assertEqual(affected, [])
        self.assertIn("3 of the 5", notices[0])
        self.assertEqual(table.writes, 0)

    def test_mtf_summary_totals_every_batch(self):
        table = FakeBreakdownTable([])
        table.sync(
            [
                make_order("o1", "BUY", 5, 100.0, product="MTF"),
                make_order("o2", "BUY", 5, 110.0, product="MTF"),
            ]
        )
        self.assertEqual(table.summary("ABC")["total_qty"], 10)
        self.assertEqual(table.summary("ABC")["buy_avg"], 105.0)

    def test_buy_does_not_overwrite_summary_without_batches(self):
        table = FakeBreakdownTable([summary_row(10, trade_type="MTF")])
        affected, notices = table.sync([make_order("o1", "BUY", 5, 100.0, product="MTF")])
        self.assertEqual(affected, [])
        self.assertIn("no batches", notices[0])
        self.assertEqual(table.summary("ABC")["total_qty"], 10)


class KiteComparisonTests(unittest.TestCase):
    def compare(self, kite_quantity, breakdown_quantity, orders=(), summary_quantity=None):
        """Compare a holding whose orders are already part of the breakdown quantity."""
        source_ids = ",".join(
            order["order_id"] + (f":{order['filled_quantity']}" if order["transaction_type"] == "SELL" else "")
            for order in orders
        )
        self.breakdown_df = pd.DataFrame(
            [
                summary_row(breakdown_quantity if summary_quantity is None else summary_quantity),
                batch_row(breakdown_quantity, 100.0, id=2, source_order_ids=source_ids),
            ]
        )
        self.holdings_df = pd.DataFrame(
            [{"tradingsymbol": "ABC", "quantity": kite_quantity, "average_price": 100.0}]
        )
        self.orders = list(orders)
        comparison = getHldgBrk.build_holdings_comparison(
            self.holdings_df, self.breakdown_df, self.orders
        )
        self.assertEqual(len(comparison), 1)
        return comparison.loc[0, "Status"], comparison.loc[0, "Difference"]

    def suggestions(self):
        return getHldgBrk.build_holdings_breakdown_reconciliation_suggestions(
            self.holdings_df, self.breakdown_df, orders=self.orders
        )

    def test_todays_trades_match_before_and_after_kite_settles_them(self):
        buy, sell = make_order("o1", "BUY", 5, 100.0), make_order("o2", "SELL", 3, 100.0)
        for orders, expected in (([buy], 15), ([sell], 7), ([buy, sell], 12)):
            for kite_quantity in (10, expected):
                with self.subTest(expected=expected, kite=kite_quantity):
                    status, difference = self.compare(kite_quantity, expected, orders)
                    self.assertTrue(status.startswith("Matches"))
                    self.assertEqual(difference, 0)
                    self.assertTrue(self.suggestions().empty)

    def test_difference_on_a_traded_stock_is_shown_without_a_suggestion(self):
        status, difference = self.compare(20, 15, [make_order("o1", "BUY", 3, 100.0)])
        self.assertIn("Kite has 5 more; traded today", status)
        self.assertEqual(difference, 5)
        self.assertTrue(self.suggestions().empty)

    def test_differences_and_summary_mismatch_are_reported(self):
        self.assertEqual(self.compare(10, 10), ("Matches", 0))
        self.assertEqual(self.compare(8, 10), ("Kite has 2 fewer", -2))
        self.assertEqual(len(self.suggestions()), 1)
        self.assertEqual(self.compare(10, 10, summary_quantity=9), ("Summary differs from batches", 0))

    def test_stocks_without_an_isin_are_compared_separately(self):
        breakdown_df = pd.DataFrame(
            [
                {**row, "symbol": symbol, "isin": float("nan")}
                for symbol in ("ABC", "XYZ")
                for row in (summary_row(5), batch_row(5, 100.0))
            ]
        )
        holdings_df = pd.DataFrame(
            [{"tradingsymbol": symbol, "isin": "", "quantity": 5} for symbol in ("ABC", "XYZ")]
        )
        comparison = getHldgBrk.build_holdings_comparison(holdings_df, breakdown_df)
        self.assertEqual(comparison["Symbol"].tolist(), ["ABC", "XYZ"])
        self.assertEqual(comparison["Status"].tolist(), ["Matches", "Matches"])

    def test_unsaved_sell_needs_review(self):
        order = make_order("o1", "SELL", 5, 120.0)
        breakdown_df = pd.DataFrame([summary_row(3), batch_row(3, 100.0, id=2)])
        pending = getHldgBrk.build_holdings_breakdown_order_suggestions([order], breakdown_df)
        comparison = getHldgBrk.build_holdings_comparison(
            pd.DataFrame([{"tradingsymbol": "ABC", "quantity": 0}]), breakdown_df, [order], pending
        )
        self.assertEqual(comparison.loc[0, "Status"], "Today's order needs review")

    def test_missing_share_price(self):
        for kite_average, price in ((110.0, 160.0), (83.33, 0.0), (50.0, None), (0.0, None)):
            with self.subTest(kite_average):
                self.compare(12, 10)
                self.holdings_df["average_price"] = kite_average
                suggested = self.suggestions().loc[0, "Price"]
                if price is None:
                    self.assertTrue(pd.isna(suggested))
                else:
                    self.assertEqual(suggested, price)


class BatchEditorTests(unittest.TestCase):
    def setUp(self):
        self.table = FakeBreakdownTable(
            [
                summary_row(15),
                batch_row(10, 100.0, "2026-01-01", source_order_ids="old"),
                batch_row(5, 130.0, "2026-02-01"),
            ]
        )
        self.original = getHldgBrk.build_batch_editor_rows(self.table.load(), "ABC")

    def new_row(self, quantity, price, **extra):
        return pd.DataFrame(
            [{"Date": pd.Timestamp("2026-03-01"), "Qty": quantity, "Price": price, **extra}]
        )

    def save(self, edited):
        plan = getHldgBrk.plan_batch_edits(self.original, edited)
        self.assertEqual(plan["errors"], [])
        self.table.run(getHldgBrk.save_batch_edits, "ABC", self.original, plan, {})

    def test_change_add_and_delete_update_the_summary(self):
        edited = self.original.copy()
        edited.loc[0, "Qty"] = 8
        edited = pd.concat([edited.drop(index=1), self.new_row(2, 150.0)], ignore_index=True)
        self.save(edited)
        batches = [row for row in self.table.rows if row["row_type"] == "BATCH"]
        self.assertEqual([(row["batch_qty"], row["batch_price"]) for row in batches], [(8, 100.0), (2, 150.0)])
        self.assertEqual(batches[0]["source_order_ids"], "old")
        self.assertEqual(self.table.summary("ABC")["total_qty"], 10)
        self.assertEqual(self.table.summary("ABC")["buy_avg"], 110.0)

    def test_unchanged_table_and_blank_rows_need_no_writes(self):
        edited = pd.concat(
            [self.original, pd.DataFrame([{"MTF?": False, "Bonus?": False}])], ignore_index=True
        )
        self.assertEqual(
            getHldgBrk.plan_batch_edits(self.original, edited),
            {"updates": {}, "inserts": [], "deletes": [], "errors": []},
        )

    def test_invalid_rows_are_rejected(self):
        for quantity, price, extra in (
            (None, 10.0, {}), (0, 10.0, {}), (1.5, 10.0, {}), (5, None, {}), (5, 0.0, {}),
            (5, 0.0, {"MTF?": True, "Bonus?": True}), (5, 10.0, {"Date": pd.Timestamp("2999-01-01")}),
        ):
            with self.subTest(quantity=quantity, price=price, extra=extra):
                edited = pd.concat([self.original, self.new_row(quantity, price, **extra)], ignore_index=True)
                self.assertTrue(getHldgBrk.plan_batch_edits(self.original, edited)["errors"])
        bonus = pd.concat([self.original, self.new_row(5, 0.0, **{"Bonus?": True})], ignore_index=True)
        plan = getHldgBrk.plan_batch_edits(self.original, bonus)
        self.assertEqual((plan["errors"], plan["inserts"][0]["trade_type"]), ([], "BONUS"))

    def test_deletes_that_would_lose_shares_are_rejected(self):
        plan = getHldgBrk.plan_batch_edits(self.original, self.original.iloc[1:], {"2"})
        self.assertIn("today's orders", plan["errors"][0])
        plan = getHldgBrk.plan_batch_edits(self.original, self.original.iloc[:0])
        self.assertIn("Keep at least one batch", plan["errors"][0])

    def test_save_stops_when_batches_changed_elsewhere(self):
        edited = self.original.copy()
        edited.loc[0, "Qty"] = 8
        for change in (
            lambda: self.table.update(3, {"batch_qty": 4}),
            lambda: self.table.insert(batch_row(1, 90.0)),
        ):
            self.setUp()
            change()
            writes = self.table.writes
            with self.assertRaisesRegex(ValueError, "changed since"):
                self.save(edited)
            self.assertEqual(self.table.writes, writes)

    def test_new_stock_and_summary_without_batches_get_batches(self):
        for rows, total in (([], 5), ([summary_row(10, trade_type="MTF", trade_date="2026-01-01")], 15)):
            with self.subTest(total=total):
                self.table = FakeBreakdownTable(rows)
                self.original = getHldgBrk.build_batch_editor_rows(self.table.load(), "ABC")
                self.save(pd.concat([self.original, self.new_row(5, 100.0)], ignore_index=True))
                self.assertEqual(self.table.summary("ABC")["total_qty"], total)


if __name__ == "__main__":
    unittest.main()