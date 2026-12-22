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
        self.assertEqual(by_symbol["BUYME"]["Price"], 200.0)
        self.assertFalse(by_symbol["BUYME"]["Exit?"])
        self.assertEqual(by_symbol["MTFONLY"]["Qty"], 5)
        self.assertEqual(by_symbol["MTFONLY"]["Price"], 300.0)
        self.assertTrue(by_symbol["MTFONLY"]["MTF?"])
        self.assertEqual(by_symbol["SELLME"]["Exit Qty"], 4)
        self.assertTrue(by_symbol["SELLME"]["Exit?"])


if __name__ == "__main__":
    unittest.main()